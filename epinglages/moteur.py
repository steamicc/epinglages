"""Un passage du moteur, en deux temps, sur deux machines.

preparer : lit l'état, choisit l'action, écrit les versions et en tire un correctif. Il télécharge
           des fichiers et lance des commandes (npm, scripts) : il n'a qu'un jeton en lecture.
publier  : refait le commit depuis le correctif, pousse, ouvre la PR, active la fusion, tient les
           issues. Il a le jeton de l'App, n'exécute rien de ce que preparer a téléchargé, et
           refuse un correctif qui touche à .github/.
Le plan passe de l'un à l'autre par un fichier JSON.
"""

import base64
import json
import os
import subprocess
import textwrap
from pathlib import Path

from . import github
from .decision import decider
from .sources import Echec, charger, lancer

# Un script lancé par preparer a pu écrire dans .git : ni ses hooks ni son fsmonitor ne servent.
SUR = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "commit.gpgsign=false"]
IDENTITE = ("-c", "user.name=epinglages", "-c", "user.email=epinglages@localhost")


def git(racine, *args, env=None, entree=None, brut=False):
    res = subprocess.run(["git", *SUR, *args], cwd=racine, capture_output=True, input=entree,
                         env={**os.environ, **(env or {})}, check=False)
    if res.returncode:
        raise RuntimeError(f"git {args[0]} : {res.stderr.decode(errors='replace').strip()[:800]}")
    return res.stdout if brut else res.stdout.decode().strip()


def avertir(texte):
    print("::warning::" + texte.replace("%", "%25").replace("\n", "%0A"))


def remettre(racine, commit):
    git(racine, "reset", "--hard", "--quiet", commit)
    git(racine, "clean", "-fdq")  # sans -x : node_modules et .external restent


def titre_du_lot(conf, lot):
    if len(lot) == 1:
        resume = f"{lot[0]['source']} {lot[0]['nouvelle']}"
    else:
        resume = f"{len(lot)} versions ({', '.join(e['source'] for e in lot)})"
    titre = conf["titre"].replace("{resume}", resume)
    if len(titre) > 72:
        resume = f"{len(lot)} versions" if len(lot) > 1 else lot[0]["source"]
        titre = conf["titre"].replace("{resume}", resume)
    return titre


def corps_de_pr(lot, action):
    lignes = ["| Source | Avant | Après |", "| --- | --- | --- |"]
    for e in lot:
        apres = f"[{e['nouvelle']}]({e['lien']})" if e["lien"] else e["nouvelle"]
        lignes.append(f"| {e['source']} | {e['ancienne'] or '—'} | {apres} |")
    notes = [f"### {e['source']}\n\n{e['note']}" for e in lot if e["note"]]
    return "\n\n".join([
        f"Versions amont à épingler ({action.raison}).", "\n".join(lignes), *notes,
        ("La PR est fusionnée dès que la CI est verte. Si elle est rouge, le moteur la refait avec "
        "moins de versions, jusqu'à isoler celle qui casse.\n\nPour garder la main : l'étiquette "
        "`garder-ouverte`, un commit ajouté ou le brouillon. Pour refuser ces versions : fermer la PR."),
        github.marque(versions={e["source"]: e["nouvelle"] for e in lot}, essais=action.essais,
                      relances=action.relances),
    ])


def a_reprendre(attend, epinglees):
    """Une version bloquée a pu échouer faute d'une autre source, elle aussi en retard : elle est
    réessayée une fois, quand toutes celles-là ont avancé."""
    return bool(attend) and all(epinglees.get(s, v) != v for s, v in attend.items())


def fichiers_interdits(racine, base):
    touches = git(racine, "diff", "--cached", "--name-only", "--no-renames", "-z", base).split("\0")
    return [f for f in touches if f.lower().startswith(".github/")]


def preparer(racine, conf, depot, distant, temporaire):
    issues = depot.issues()
    pr = depot.pr()
    refusee = None if pr else depot.refusee()
    # Lue après la PR : si elle vient d'être fusionnée, ses versions sont dans cette tête de main.
    base = depot.tete_main()
    if base != git(racine, "rev-parse", "HEAD"):
        git(racine, "fetch", "--quiet", "--depth", "1", distant, base)
        remettre(racine, base)

    sources, retard, a_jour, echecs, incompletes = {}, {}, [], {}, {}
    epinglees, illisibles = {}, set()
    for s in charger(conf, racine, temporaire):
        try:
            if s.en_retard():
                sources[s.nom], retard[s.nom] = s, s.nouvelle
            elif s.complete and not s.incomplete:
                a_jour.append(s.nom)
            if s.incomplete:
                incompletes[s.nom] = s.incomplete
            epinglees[s.nom] = s.ancienne
            print(f"{s.nom} : {s.ancienne or 'à jour'}" + (f" -> {s.nouvelle}" if s.nom in retard else ""))
        except (Echec, ValueError, KeyError, OSError) as e:
            avertir(f"{s.nom} : lecture impossible, au passage suivant. {e}")
            illisibles.add(s.nom)
    # Une source dont l'écriture a échoué est toujours réessayée : seuls la CI ou un refus bloquent.
    bloquees = {s: v for s, (_, v, genre, attend) in issues.items()
                if genre == "refus" or genre == "ci" and not a_reprendre(attend, epinglees)}
    if refusee:
        bloquees |= refusee[1]
    main = depot.main(pr, base) if pr and pr.ci == "rouge" and not pr.humaine else None
    action = decider(retard, bloquees, pr, main)
    print(f"Décision : {action.genre} {', '.join(action.sources)} ({action.raison})")

    lot = []
    if action.sources and conf.get("preparation"):
        lancer(conf["preparation"], dossier=racine, reprises=1)
    for nom in action.sources:
        s, avant = sources[nom], git(racine, "rev-parse", "HEAD")
        try:
            note = s.appliquer()
            git(racine, "add", "-A")
            if interdits := fichiers_interdits(racine, "HEAD"):
                raise Echec(f"elle modifie {', '.join(interdits)}, ce que le moteur refuse")
            if not git(racine, "status", "--porcelain"):
                print(f"{nom} : aucun changement")
                continue
            git(racine, *IDENTITE, "commit", "--quiet", "-m", f"chore: {nom} {s.nouvelle}")
            lot.append({"source": nom, "ancienne": s.ancienne, "nouvelle": s.nouvelle, "lien": s.lien, "note": note})
        except (Echec, ValueError, KeyError, OSError, RuntimeError) as e:
            avertir(f"{nom} : écriture impossible. {e}")
            echecs[nom] = {"version": s.nouvelle, "erreur": str(e), "lien": s.lien}
            remettre(racine, avant)
            if conf.get("preparation"):
                # node_modules peut garder la version refusée, et une autre source s'en servir.
                lancer(conf["preparation"], dossier=racine, reprises=1)

    genre = action.genre if lot or action.genre != "proposer" else "rien"
    if genre == "rien" and pr and not action.bloquer and illisibles & set(pr.versions):
        genre = "attendre"  # Une panne de lecture ne vide pas la PR.
    debloquer = {s: issues[s][0] for s in a_jour if s in issues}
    if github.ALERTE in issues and (pr is None or pr.ci == "vert"):
        debloquer[github.ALERTE] = issues[github.ALERTE][0]
    plan = {
        "genre": genre,
        "base": base, "pr": pr and {"numero": pr.numero, "tete": pr.tete, "base": pr.base}, "lot": lot,
        "main_rouge": bool(main) and main.ci in ("rouge", "annule"), "raison": action.raison, "echecs": echecs,
        "refus": refusee and {"numero": refusee[0], "versions": refusee[1]}, "alerte": action.alerte,
        "bloquer": {s: {"version": v, "lien": sources[s].lien,
                        # Une seule reprise par version : au second blocage, plus rien à attendre.
                        "attend": {} if s in issues and issues[s][1:3] == (v, "ci") else
                        {r: epinglees[r] for r in retard if r != s}}
                    for s, v in action.bloquer.items()},
        # Ne remplace pas l'issue d'une version bloquée ou impossible à écrire.
        "incompletes": {s: v for s, v in incompletes.items()
                        if s not in bloquees and s not in echecs and s not in action.bloquer},
        "debloquer": debloquer,
    }
    if lot:
        details = [f"- {e['source']} : {e['ancienne'] or 'aucune'} -> {e['nouvelle']}" for e in lot]
        plan["titre"] = titre_du_lot(conf, lot)
        plan["corps"] = corps_de_pr(lot, action)
        plan["details"] = "\n".join(textwrap.fill(d, 100, subsequent_indent="  ") for d in details)
        plan["correctif"] = base64.b64encode(git(
            racine, "diff", "--binary", "--full-index", "--no-renames", "--no-ext-diff", "--no-textconv",
            "--src-prefix=a/", "--dst-prefix=b/", base, "HEAD", brut=True)).decode()
    plan["agir"] = plan["genre"] in ("laisser", "relancer-main", "fusionner", "proposer") or bool(
        plan["genre"] == "rien" and pr) or any(
        plan[c] for c in ("bloquer", "echecs", "incompletes", "refus", "debloquer", "alerte"))
    return plan


SUITE = (
    "Les autres versions continuent d'être épinglées, et le dépôt garde l'ancienne version de "
    "celle-ci.\n\nPour débloquer : corriger le dépôt puis fermer cette issue (ou `Closes` dans la PR "
    "de correction), et la même version est réessayée. Une version plus récente est essayée sans "
    "attendre. L'issue se ferme seule quand la source est à jour."
)
ALERTES = {
    "main-rouge": "La CI de `main` reste rouge après plusieurs relances. Les épinglages attendent : aucune "
                  "version n'est en cause. Le moteur la relance encore toutes les six heures, et reprend "
                  "dès que `main` est réparé. Si une des versions de la PR le répare mais qu'une autre "
                  "casse la CI, fermer la PR, puis l'issue de la version à reprendre.",
    "sans-verdict": "La CI de la PR d'épinglage a été annulée ou n'est jamais partie, plusieurs fois de suite. "
                    "Aucune version n'est en cause. Le moteur réessaie toutes les trois heures.",
}


def tenir_les_issues(plan, depot):
    pr = plan["pr"]
    for source, b in plan["bloquer"].items():
        depot.bloquer(source, b["version"], "ci", f"Épinglage bloqué : {source} {b['version']}",
                      f"La version [{b['version']}]({b['lien']}) de `{source}`, seule dans la PR #{pr['numero']}, "
                      f"laisse la CI rouge à chaque essai, alors que celle de `main` est verte.\n\n{SUITE}", b["attend"])
    if refus := plan["refus"]:
        for source, version in refus["versions"].items():
            depot.bloquer(source, version, "refus", f"Épinglage refusé : {source} {version}",
                          f"La PR #{refus['numero']}, qui épinglait `{source}` {version}, a été fermée sans être "
                          f"fusionnée. Pour reprendre cette version seulement, fermer cette issue.\n\n{SUITE}")
        depot.noter_refus(refus["numero"])
    for source, e in plan["echecs"].items():
        bloc = "`" * 4
        depot.bloquer(source, e["version"], "ecriture", f"Épinglage bloqué : {source} {e['version']}",
                      f"La version {e['version']} de `{source}` n'a pas pu être écrite. Le moteur réessaie à "
                      f"chaque passage.\n\n{bloc}\n{e['erreur']}\n{bloc}\n\n{SUITE}")
    for source, version in plan["incompletes"].items():
        depot.bloquer(source, version, "incomplete", f"Release incomplète : {source} {version}",
                      f"La release {version} de `{source}` est publiée depuis plusieurs jours sans le fichier "
                      "attendu : le dépôt garde la dernière version complète. Voir le workflow de release en "
                      "amont. L'issue se ferme seule quand une version complète est épinglée.")
    if plan["alerte"]:
        depot.bloquer(github.ALERTE, plan["alerte"], "alerte", "Épinglages en attente : panne de la CI",
                      ALERTES[plan["alerte"]])
    for source, numero in plan["debloquer"].items():
        depot.debloquer(numero, "La CI répond de nouveau" if source == github.ALERTE else f"`{source}` est à jour")


def refaire_le_commit(racine, plan, distant, identite):
    """Le commit du correctif, posé sur la base lue sur main. Rien n'est écrit dans le dossier de
    travail : ni filtre ni attribut du correctif ne servent."""
    base = plan["base"]
    git(racine, "fetch", "--quiet", "--depth", "1", distant, base)
    git(racine, "read-tree", base)
    git(racine, "apply", "--cached", "--whitespace=nowarn", entree=base64.b64decode(plan["correctif"]))
    if interdits := fichiers_interdits(racine, base):
        raise RuntimeError(f"correctif refusé, il touche à {', '.join(interdits)}")
    nom, courriel = identite
    env = {f"GIT_{role}_{quoi}": v for role in ("AUTHOR", "COMMITTER")
           for quoi, v in (("NAME", nom), ("EMAIL", courriel))}
    return git(racine, "commit-tree", git(racine, "write-tree"), "-p", base,
               "-m", plan["titre"], "-m", plan["details"], env=env)


def publier(racine, plan, depot, distant, identite):
    pr = plan["pr"]
    actuelle = depot.pr()
    if (actuelle and actuelle.tete) != (pr and pr["tete"]) or (
            actuelle and actuelle.humaine and plan["genre"] not in ("laisser", "attendre")):
        # Fusionnée, fermée ou reprise par un humain pendant la préparation.
        print("::notice::La PR a changé pendant la préparation : au passage suivant.")
        return
    tenir_les_issues(plan, depot)

    if plan["genre"] == "laisser":
        depot.laisser(pr["numero"])
    elif plan["genre"] == "relancer-main":
        if plan["main_rouge"]:
            depot.douter(pr["numero"])
        depot.relancer(pr["base"])
    elif plan["genre"] == "fusionner":
        depot.fusionner(pr["numero"])
    elif plan["genre"] == "proposer":
        commit = refaire_le_commit(racine, plan, distant, identite)
        # Bail : la poussée est refusée si la branche a bougé depuis la lecture de l'état. Sans PR,
        # une branche restée d'un passage interrompu est remplacée.
        ref = f"refs/heads/{github.BRANCHE}"
        attendue = pr["tete"] if pr else (git(racine, "ls-remote", distant, ref).split("\t")[0])
        git(racine, "push", "--quiet", f"--force-with-lease={ref}:{attendue}", distant, f"{commit}:{ref}")
        numero = depot.proposer(pr and pr["numero"], plan["titre"], plan["corps"])
        depot.fusionner(numero)
        print(f"::notice::PR #{numero} : {plan['titre']}")
    elif plan["genre"] == "rien" and pr:
        depot.fermer_pr(pr["numero"], 
                        "Aucune version de cette PR ne reste à épingler, ou aucune n'a pu être écrite : fermée par "
                        "le moteur. Il ouvre une autre PR dès qu'il y a une version à proposer.")


def lire_plan(chemin):
    return json.loads(Path(chemin).read_text())

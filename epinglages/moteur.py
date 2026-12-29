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
from .textes import LANGUES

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


def corps_de_pr(lot, action, textes):
    lignes = [textes["colonnes"], "| --- | --- | --- |"]
    for e in lot:
        apres = f"[{e['nouvelle']}]({e['lien']})" if e["lien"] else e["nouvelle"]
        lignes.append(f"| {e['source']} | {e['ancienne'] or '—'} | {apres} |")
    notes = [f"### {e['source']}\n\n{e['note']}" for e in lot if e["note"]]
    return "\n\n".join([
        textes["pr"], "\n".join(lignes), *notes, textes["mode"],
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
    langue = conf.get("langue", "fr")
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
        "genre": genre, "langue": langue, "signature": conf.get("signature", False),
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
        aucune, deux_points = LANGUES[langue]["aucune"], " :" if langue == "fr" else ":"
        details = [f"- {e['source']}{deux_points} {e['ancienne'] or aucune} -> {e['nouvelle']}" for e in lot]
        plan["titre"] = titre_du_lot(conf, lot)
        plan["corps"] = corps_de_pr(lot, action, LANGUES[langue])
        plan["details"] = "\n".join(textwrap.fill(d, 100, subsequent_indent="  ") for d in details)
        plan["correctif"] = base64.b64encode(git(
            racine, "diff", "--binary", "--full-index", "--no-renames", "--no-ext-diff", "--no-textconv",
            "--src-prefix=a/", "--dst-prefix=b/", base, "HEAD", brut=True)).decode()
    plan["agir"] = plan["genre"] in ("laisser", "relancer-main", "fusionner", "proposer") or bool(
        plan["genre"] == "rien" and pr) or any(
        plan[c] for c in ("bloquer", "echecs", "incompletes", "refus", "debloquer", "alerte"))
    return plan


def tenir_les_issues(plan, depot):
    textes = LANGUES[plan["langue"]]

    def bloquer(source, version, genre, titre, corps, attend=None, **champs):
        champs = {"source": source, "version": version, **champs}
        depot.bloquer(source, version, genre, textes[titre].format(**champs), textes[corps].format(**champs)
                      + (champs.get("detail", "") + "\n\n" + textes["suite"] if genre != "incomplete" else ""), attend)

    for source, b in plan["bloquer"].items():
        bloquer(source, b["version"], "ci", "bloque", "ci", b["attend"], lien=b["lien"], pr=plan["pr"]["numero"])
    if refus := plan["refus"]:
        for source, version in refus["versions"].items():
            bloquer(source, version, "refus", "refuse", "refus", pr=refus["numero"])
        depot.noter_refus(refus["numero"])
    for source, e in plan["echecs"].items():
        bloc = "`" * 4
        bloquer(source, e["version"], "ecriture", "bloque", "ecriture",
                detail=f"\n\n{bloc}\n{e['erreur']}\n{bloc}")
    for source, version in plan["incompletes"].items():
        bloquer(source, version, "incomplete", "incomplete_titre", "incomplete")
    if plan["alerte"]:
        depot.bloquer(github.ALERTE, plan["alerte"], "alerte", textes["alerte"], textes[plan["alerte"]])
    for source, numero in plan["debloquer"].items():
        depot.debloquer(numero, textes["repond" if source == github.ALERTE else "a_jour"].format(source=source))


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
    messages = [plan["titre"], plan["details"]] + [f"Signed-off-by: {nom} <{courriel}>"] * plan["signature"]
    return git(racine, "commit-tree", git(racine, "write-tree"), "-p", base,
               *(a for m in messages for a in ("-m", m)), env=env)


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
        depot.fermer_pr(pr["numero"], LANGUES[plan["langue"]]["fermee"])


def lire_plan(chemin):
    return json.loads(Path(chemin).read_text())

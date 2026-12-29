"""Un passage du moteur, en deux temps.

preparer : lit l'état, choisit l'action, écrit les versions et fait le commit. Il télécharge des
           fichiers et lance des commandes (npm, scripts) : il tourne sans jeton d'écriture.
publier  : pousse, ouvre la PR, active la fusion, tient les issues. Il a le jeton de l'App et
           n'exécute rien de ce que preparer a téléchargé.
Le plan passe de l'un à l'autre par un fichier JSON.
"""

import json
import os
import subprocess
from pathlib import Path

from . import github
from .decision import decider
from .sources import Echec, charger

# Un script lancé par preparer a pu écrire dans .git : ni ses hooks ni son fsmonitor ne servent.
SUR = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "commit.gpgsign=false"]


def git(racine, *args, env=None):
    res = subprocess.run(["git", *SUR, *args], cwd=racine, capture_output=True, text=True,
                         env={**os.environ, **(env or {})}, check=False)
    if res.returncode:
        raise RuntimeError(f"git {args[0]} : {res.stderr.strip()[:800]}")
    return res.stdout.strip()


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
        titre = conf["titre"].replace("{resume}", f"{len(lot)} versions")
    return titre


def corps_de_pr(lot, essais, raison):
    lignes = ["| Source | Avant | Après |", "| --- | --- | --- |"]
    for e in lot:
        apres = f"[{e['nouvelle']}]({e['lien']})" if e["lien"] else e["nouvelle"]
        lignes.append(f"| {e['source']} | {e['ancienne'] or '—'} | {apres} |")
    notes = [f"### {e['source']}\n\n{e['note']}" for e in lot if e["note"]]
    return "\n\n".join([
        f"Versions amont à épingler ({raison}).", "\n".join(lignes), *notes,
        ("La PR est fusionnée dès que la CI est verte. Si elle est rouge, le moteur la refait avec "
        "moins de versions, jusqu'à isoler celle qui casse. Étiquette `garder-ouverte` : le moteur "
        "n'y touche plus."),
        github.marque(versions={e["source"]: e["nouvelle"] for e in lot}, essais=essais),
    ])


def preparer(racine, conf, depot, temporaire):
    base = git(racine, "rev-parse", "HEAD")
    issues = depot.issues()
    pr = depot.pr()
    sources, retard, a_jour, echecs = {}, {}, [], {}
    for s in charger(conf, racine, temporaire):
        try:
            if s.en_retard():
                sources[s.nom], retard[s.nom] = s, s.nouvelle
            elif s.complete:
                a_jour.append(s.nom)
            print(f"{s.nom} : {s.ancienne or 'à jour'}" + (f" -> {s.nouvelle}" if s.nom in retard else ""))
        except (Echec, ValueError, KeyError, OSError) as e:
            avertir(f"{s.nom} : lecture impossible, au passage suivant. {e}")
    # Une source dont l'écriture a échoué est toujours réessayée : seule la CI bloque une version.
    bloquees = {s: v for s, (_, v, genre) in issues.items() if genre == "ci"}
    main_rouge = bool(pr) and pr.ci == "rouge" and depot.main_rouge(base)
    action = decider(retard, bloquees, pr, main_rouge)
    print(f"Décision : {action.genre} {', '.join(action.sources)} ({action.raison})")

    lot = []
    for nom in action.sources:
        s, avant = sources[nom], git(racine, "rev-parse", "HEAD")
        try:
            note = s.appliquer()
            git(racine, "add", "-A")
            if not git(racine, "status", "--porcelain"):
                print(f"{nom} : aucun changement")
                continue
            git(racine, *IDENTITE, "commit", "--quiet", "-m", f"chore: {nom} {s.nouvelle}")
            lot.append({"source": nom, "ancienne": s.ancienne, "nouvelle": s.nouvelle, "lien": s.lien, "note": note})
        except (Echec, ValueError, KeyError, OSError, RuntimeError) as e:
            avertir(f"{nom} : écriture impossible. {e}")
            echecs[nom] = {"version": s.nouvelle, "erreur": str(e), "lien": s.lien}
            remettre(racine, avant)
    git(racine, "reset", "--soft", base)

    plan = {
        "genre": action.genre if lot or action.genre != "proposer" else "rien",
        "base": base, "pr": pr and {"numero": pr.numero, "tete": pr.tete}, "lot": lot,
        "essais": action.essais, "raison": action.raison, "echecs": echecs,
        "bloquer": {s: {"version": v, "lien": sources[s].lien} for s, v in action.bloquer.items()},
        "debloquer": {s: issues[s][0] for s in a_jour if s in issues},
    }
    if lot:
        plan["titre"] = titre_du_lot(conf, lot)
        plan["corps"] = corps_de_pr(lot, action.essais, action.raison)
        details = "\n".join(f"- {e['source']} : {e['ancienne'] or 'aucune'} -> {e['nouvelle']}" for e in lot)
        git(racine, *IDENTITE, "commit", "--quiet", "-m", plan["titre"], "-m", details)
        plan["commit"] = git(racine, "rev-parse", "HEAD")
    return plan


# Identité provisoire : publier refait le commit au nom du robot.
IDENTITE = ("-c", "user.name=epinglages", "-c", "user.email=epinglages@localhost")

SUITE = (
    "Les autres versions continuent d'être épinglées, et le dépôt garde l'ancienne version de "
    "celle-ci.\n\nPour débloquer : corriger le dépôt puis fermer cette issue (ou `Closes` dans la PR "
    "de correction), et la même version est réessayée. Une version plus récente est essayée sans "
    "attendre. L'issue se ferme seule quand la source est à jour."
)


def publier(racine, plan, depot, distant, identite):
    pr = plan["pr"]
    for source, b in plan["bloquer"].items():
        depot.bloquer(source, b["version"], "ci",
                      f"La version [{b['version']}]({b['lien']}) de `{source}`, seule dans la PR #{pr['numero']}, "
                      f"laisse la CI rouge après deux essais.\n\n{SUITE}")
    for source, e in plan["echecs"].items():
        bloc = "`" * 4
        depot.bloquer(source, e["version"], "ecriture",
                      f"La version {e['version']} de `{source}` n'a pas pu être écrite. Le moteur réessaie à "
                      f"chaque passage.\n\n{bloc}\n{e['erreur']}\n{bloc}\n\n{SUITE}")
    for source, numero in plan["debloquer"].items():
        depot.debloquer(source, numero)

    if plan["genre"] == "relancer-main":
        depot.relancer(plan["base"])
    elif plan["genre"] == "fusionner":
        depot.fusionner(pr["numero"])
    elif plan["genre"] == "proposer":
        nom, courriel = identite
        git(racine, "reset", "--hard", "--quiet", plan["commit"])
        git(racine, "-c", f"user.name={nom}", "-c", f"user.email={courriel}",
            "commit", "--amend", "--quiet", "--reset-author", "--no-edit")
        # Bail : la poussée est refusée si la branche a bougé depuis la lecture de l'état. Sans PR,
        # une branche restée d'un passage interrompu est remplacée.
        ref = f"refs/heads/{github.BRANCHE}"
        attendue = pr["tete"] if pr else (git(racine, "ls-remote", distant, ref).split("\t")[0])
        git(racine, "push", "--quiet", f"--force-with-lease={ref}:{attendue}", distant, f"HEAD:{ref}")
        numero = depot.proposer(pr and pr["numero"], plan["titre"], plan["corps"])
        depot.fusionner(numero)
        print(f"::notice::PR #{numero} : {plan['titre']}")
    elif plan["genre"] == "rien" and pr:
        depot.fermer_pr(pr["numero"], "Plus rien à épingler dans cette PR : fermée par le moteur.")


def lire_plan(chemin):
    return json.loads(Path(chemin).read_text())

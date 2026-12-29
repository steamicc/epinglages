"""Lecture et écriture de l'état sur GitHub, par `gh`. Le reste du moteur n'y touche pas."""

import json
import re
import subprocess
import time
from datetime import UTC, datetime

from .decision import PR

BRANCHE = "chore/epinglages"
ETIQUETTE = "epinglage-bloque"
CI_MAX_HEURES = 3
MARQUE = re.compile(r"<!-- epinglages (\{.*?\}) -->")


def marque(**contenu):
    return f"<!-- epinglages {json.dumps(contenu, ensure_ascii=False)} -->"


def lire_marque(texte):
    m = MARQUE.search(texte or "")
    return json.loads(m.group(1)) if m else {}


def gh(*args, entree=None):
    for essai in range(4):
        res = subprocess.run(["gh", *args], input=entree, capture_output=True, text=True, check=False)
        if res.returncode == 0:
            return res.stdout
        if essai == 3 or not re.search(r"HTTP 5\d\d|timeout|connection", res.stderr, re.IGNORECASE):
            break
        time.sleep(3 * 2**essai)
    raise RuntimeError(f"gh {' '.join(args[:4])} : {res.stderr.strip()[:500]}")


def api(chemin, **champs):
    args = ["api", chemin]
    methode = champs.pop("methode", None)
    if methode:
        args += ["-X", methode]
    if champs:
        args += ["--input", "-"]
    sortie = gh(*args, entree=json.dumps(champs) if champs else None)
    return json.loads(sortie) if sortie.strip() else None


def etat_ci(runs, exiges):
    """« rouge » dès qu'un check exigé a échoué, « vert » s'ils sont tous passés."""
    etats = []
    for nom in exiges:
        siens = [r for r in runs if r["name"] == nom]
        if not siens or (dernier := max(siens, key=lambda r: r["id"]))["status"] != "completed":
            etats.append("attente")
        else:
            etats.append("vert" if dernier["conclusion"] in ("success", "neutral", "skipped") else "rouge")
    return "rouge" if "rouge" in etats else "attente" if "attente" in etats else "vert"


class Depot:
    def __init__(self, nom, exiges, robot):
        self.nom, self.exiges, self.robot = nom, exiges, robot

    def checks(self, sha):
        return api(f"repos/{self.nom}/commits/{sha}/check-runs?per_page=100")["check_runs"]

    def pr(self):
        org = self.nom.split("/")[0]
        ouvertes = api(f"repos/{self.nom}/pulls?state=open&head={org}:{BRANCHE}")
        if not ouvertes:
            return None
        numero = ouvertes[0]["number"]
        for _ in range(6):  # « mergeable » est calculé en différé.
            p = api(f"repos/{self.nom}/pulls/{numero}")
            if p["mergeable"] is not None:
                break
            time.sleep(5)
        lu = lire_marque(p["body"])
        commits = api(f"repos/{self.nom}/pulls/{numero}/commits?per_page=100")
        humaine = (
            p["draft"]
            or p["user"]["login"] != self.robot
            or not lu.get("versions")
            or any(e["name"] == "garder-ouverte" for e in p["labels"])
            or any((c["author"] or {}).get("login") != self.robot for c in commits)
        )
        tete = p["head"]["sha"]
        date = datetime.fromisoformat(commits[-1]["commit"]["committer"]["date"])
        heures = (datetime.now(UTC) - date).total_seconds() / 3600
        return PR(numero, tete, lu.get("versions", {}), etat_ci(self.checks(tete), self.exiges),
                  lu.get("essais", 1), p["mergeable"] is False, humaine, heures > CI_MAX_HEURES)

    def main_rouge(self, sha):
        """main n'a pas toujours de CI : sans check, rien ne dit qu'il est rouge."""
        return etat_ci(self.checks(sha), self.exiges) == "rouge"

    def issues(self):
        """{source: (numéro, version, genre)} des issues de blocage ouvertes par le robot."""
        trouvees = {}
        for i in api(f"repos/{self.nom}/issues?state=open&labels={ETIQUETTE}&per_page=100"):
            lu = lire_marque(i["body"])
            if i["user"]["login"] == self.robot and "source" in lu:
                trouvees[lu["source"]] = (i["number"], lu["version"], lu["genre"])
        return trouvees

    # --- écritures : jeton de l'App ---

    def verifier_garde(self):
        """Refuse la fusion automatique si GitHub pouvait fusionner sans attendre la CI."""
        branche = api(f"repos/{self.nom}")["default_branch"]
        regles = [r for r in api(f"repos/{self.nom}/rules/branches/{branche}?per_page=100")
                  if r["type"] == "required_status_checks"]
        imposes = {c["context"] for r in regles for c in r["parameters"]["required_status_checks"]}
        if manquants := set(self.exiges) - imposes:
            raise RuntimeError(f"checks non exigés sur {branche} : {', '.join(sorted(manquants))}")
        for r in regles:
            regle = api(f"repos/{self.nom}/rulesets/{r['ruleset_id']}")
            if r["ruleset_source_type"] != "Repository" or regle.get("current_user_can_bypass") != "never":
                raise RuntimeError(f"le ruleset {r['ruleset_id']} peut être contourné par le robot")

    def fusionner(self, numero):
        self.verifier_garde()
        gh("pr", "merge", str(numero), "-R", self.nom, "--auto", "--squash")

    def proposer(self, numero, titre, corps):
        if numero:
            api(f"repos/{self.nom}/pulls/{numero}", methode="PATCH", title=titre, body=corps)
            return numero
        branche = api(f"repos/{self.nom}")["default_branch"]
        return api(f"repos/{self.nom}/pulls", methode="POST", title=titre, body=corps,
                   head=BRANCHE, base=branche)["number"]

    def fermer_pr(self, numero, raison):
        api(f"repos/{self.nom}/issues/{numero}/comments", methode="POST", body=raison)
        api(f"repos/{self.nom}/pulls/{numero}", methode="PATCH", state="closed")

    def bloquer(self, source, version, genre, corps):
        corps += "\n\n" + marque(source=source, version=version, genre=genre)
        titre = f"Épinglage bloqué : {source} {version}"
        existante = self.issues().get(source)
        if existante:
            if existante[1:] != (version, genre):
                api(f"repos/{self.nom}/issues/{existante[0]}", methode="PATCH", title=titre, body=corps)
            return
        try:
            api(f"repos/{self.nom}/labels", methode="POST", name=ETIQUETTE, color="d93f0b",
                description="Version amont qui casse la CI")
        except RuntimeError as e:
            if "already_exists" not in str(e) and "422" not in str(e):
                raise
        api(f"repos/{self.nom}/issues", methode="POST", title=titre, body=corps, labels=[ETIQUETTE])

    def debloquer(self, source, numero):
        api(f"repos/{self.nom}/issues/{numero}/comments", methode="POST",
            body=f"`{source}` est à jour : issue fermée par le robot.")
        api(f"repos/{self.nom}/issues/{numero}", methode="PATCH", state="closed")

    def relancer(self, sha, max_essais=3):
        for r in api(f"repos/{self.nom}/actions/runs?head_sha={sha}&event=push&per_page=50")["workflow_runs"]:
            if r["conclusion"] in ("failure", "timed_out", "cancelled") and r["run_attempt"] < max_essais:
                api(f"repos/{self.nom}/actions/runs/{r['id']}/rerun-failed-jobs", methode="POST")

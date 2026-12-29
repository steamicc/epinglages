"""Lecture et écriture de l'état sur GitHub, par `gh`. Le reste du moteur n'y touche pas."""

import json
import re
import subprocess
import time
from datetime import UTC, datetime

from .decision import PR, RELANCES_MAX, Main

BRANCHE = "chore/epinglages"
ETIQUETTE = "epinglage-bloque"
REFUSEE = "epinglage-refuse"
ALERTE = "*"  # source fictive de l'issue qui signale une panne de CI
CI_MAX_HEURES = 3
MAIN_REPOS_HEURES = 6
# GitHub refuse de relancer un run au-delà de 30 jours ou de 50 tentatives.
RELANCE_MAX_JOURS, RELANCE_MAX_TENTATIVES = 29, 50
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


def heures(date):
    return (datetime.now(UTC) - datetime.fromisoformat(date)).total_seconds() / 3600


def relancable(run):
    return heures(run["created_at"]) < RELANCE_MAX_JOURS * 24 and run["run_attempt"] < RELANCE_MAX_TENTATIVES


def etat_ci(checks, exiges):
    """« rouge » dès qu'un check exigé a échoué, « vert » s'ils sont tous passés, « annule » si l'un
    d'eux est fini sans verdict."""
    etats = set()
    for nom in exiges:
        siens = [c for c in checks if c["name"] == nom]
        if not siens or (dernier := max(siens, key=lambda c: c["id"]))["status"] != "completed":
            etats.add("attente")
        elif dernier["conclusion"] in ("success", "neutral", "skipped"):
            etats.add("vert")
        else:
            etats.add("rouge" if dernier["conclusion"] in ("failure", "timed_out") else "annule")
    return next((e for e in ("rouge", "attente", "annule") if e in etats), "vert")


class Depot:
    def __init__(self, nom, exiges, robot, courriel=None):
        """exiges : {nom du check: fichier du workflow qui le produit}. Le nom seul ne suffit pas :
        deux workflows peuvent avoir chacun leur job « build ». courriel : adresse des commits du
        robot, si ce n'est pas celle de son compte ; GitHub ne sait alors pas de qui ils sont."""
        self.nom, self.exiges, self.robot, self.courriel = nom, exiges, robot, courriel

    def ci(self, sha, evenement):
        """(état, dernier run de chaque workflow exigé) pour ce commit."""
        runs = {}
        for w in sorted(set(self.exiges.values())):
            lus = api(f"repos/{self.nom}/actions/workflows/{w}/runs?head_sha={sha}&event={evenement}&per_page=20")
            if lus["workflow_runs"]:
                runs[w] = max(lus["workflow_runs"], key=lambda r: r["id"])
        if not runs:
            return "absent", []
        suites = {r["check_suite_id"] for r in runs.values()}
        # Par suite et non par commit : un commit de main porte aussi les checks de tous les crons.
        checks = [c for s in sorted(suites)
                  for c in api(f"repos/{self.nom}/check-suites/{s}/check-runs?per_page=100")["check_runs"]]
        etats = set()
        for w in set(self.exiges.values()):
            if w not in runs:
                # Sur main, un workflow réservé aux PR n'a pas de run ; sur une PR, il va venir.
                etats.add("vert" if evenement == "push" else "attente")
                continue
            etat = etat_ci([c for c in checks if c["check_suite"]["id"] == runs[w]["check_suite_id"]],
                           [n for n, f in self.exiges.items() if f == w])
            if runs[w]["status"] != "completed":
                # Un check déjà rouge suffit, sauf si c'est celui d'avant une relance.
                etat = "rouge" if etat == "rouge" and runs[w]["run_attempt"] == 1 else "attente"
            elif etat == "attente":
                etat = "annule"  # run fini sans avoir lancé ce job
            etats.add(etat)
        return next((e for e in ("rouge", "attente", "annule") if e in etats), "vert"), list(runs.values())

    def tete_main(self):
        branche = api(f"repos/{self.nom}")["default_branch"]
        return api(f"repos/{self.nom}/commits/{branche}")["sha"]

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
        # Un commit du robot repris par un humain (amend, rebase) garde son auteur, pas son committer.
        mains = {self.robot if self.courriel and c["commit"][role]["email"] == self.courriel
                 else (c[role] or {}).get("login") for c in commits for role in ("author", "committer")}
        humaine = (
            p["draft"]
            or p["user"]["login"] != self.robot
            or not lu.get("versions")
            or any(e["name"] == "garder-ouverte" for e in p["labels"])
            or mains != {self.robot}
        )
        auto = ((p["auto_merge"] or {}).get("enabled_by") or {}).get("login") == self.robot
        tete = p["head"]["sha"]
        etat, runs = self.ci(tete, "pull_request")
        return PR(numero, tete, lu.get("versions", {}), "attente" if etat == "absent" else etat,
                  essais=lu.get("essais", 1), relances=lu.get("relances", 0), douteux=lu.get("douteux", False),
                  conflit=p["mergeable"] is False, humaine=humaine, auto=auto,
                  perimee=heures(commits[-1]["commit"]["committer"]["date"]) > CI_MAX_HEURES,
                  base=commits[0]["parents"][0]["sha"], ci_finie=max((r["updated_at"] for r in runs), default=""))

    def main(self, pr, tete):
        """La CI de main au commit d'où part la PR ; tete : dernier commit de main."""
        etat, runs = self.ci(pr.base, "push")
        if not runs:
            return Main(avance=pr.base != tete)
        possible = all(relancable(r) for r in runs)
        return Main(etat, max(r["run_attempt"] for r in runs) if possible else RELANCES_MAX, pr.base != tete,
                    not possible or all(r["run_started_at"] > pr.ci_finie for r in runs),
                    min(heures(r["updated_at"]) for r in runs) > MAIN_REPOS_HEURES)

    def refusee(self):
        """(numéro, versions) de la dernière PR du moteur si un humain l'a fermée sans la fusionner."""
        org = self.nom.split("/")[0]
        fermees = api(f"repos/{self.nom}/pulls?state=closed&head={org}:{BRANCHE}&sort=created&direction=desc&per_page=1")
        if not fermees or fermees[0]["merged_at"] or fermees[0]["user"]["login"] != self.robot:
            return None
        p = api(f"repos/{self.nom}/issues/{fermees[0]['number']}")
        versions = lire_marque(p["body"]).get("versions")
        if (not versions or (p["closed_by"] or {}).get("login") == self.robot
                or any(e["name"] == REFUSEE for e in p["labels"])):
            return None
        return p["number"], versions

    def issues(self):
        """{source: (numéro, version, genre, attend)} des issues ouvertes par le robot."""
        trouvees = {}
        for i in api(f"repos/{self.nom}/issues?state=open&labels={ETIQUETTE}&per_page=100"):
            lu = lire_marque(i["body"])
            if i["user"]["login"] == self.robot and "source" in lu:
                trouvees[lu["source"]] = (i["number"], lu["version"], lu["genre"], lu.get("attend", {}))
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

    def laisser(self, numero):
        gh("pr", "merge", str(numero), "-R", self.nom, "--disable-auto")

    def douter(self, numero):
        """Note dans la PR que main est rouge : son propre rouge ne compte pas."""
        corps = api(f"repos/{self.nom}/pulls/{numero}")["body"]
        lu = lire_marque(corps) | {"douteux": True}
        api(f"repos/{self.nom}/pulls/{numero}", methode="PATCH", body=MARQUE.sub(lambda _: marque(**lu), corps))

    def fermer_pr(self, numero, raison):
        api(f"repos/{self.nom}/issues/{numero}/comments", methode="POST", body=raison)
        api(f"repos/{self.nom}/pulls/{numero}", methode="PATCH", state="closed")

    def noter_refus(self, numero):
        self.etiquette(REFUSEE, "PR d'épinglage refusée : ses versions sont bloquées")
        api(f"repos/{self.nom}/issues/{numero}/labels", methode="POST", labels=[REFUSEE])

    def etiquette(self, nom, description):
        try:
            api(f"repos/{self.nom}/labels", methode="POST", name=nom, color="d93f0b", description=description)
        except RuntimeError as e:
            if "already_exists" not in str(e) and "422" not in str(e):
                raise

    def bloquer(self, source, version, genre, titre, corps, attend=None):
        """attend : {source: version épinglée} des sources en retard au moment du blocage."""
        attend = attend or {}
        corps += "\n\n" + marque(source=source, version=version, genre=genre, attend=attend)
        existante = self.issues().get(source)
        if existante:
            if existante[1:] != (version, genre, attend):
                api(f"repos/{self.nom}/issues/{existante[0]}", methode="PATCH", title=titre, body=corps)
            return
        self.etiquette(ETIQUETTE, "Épinglage qui demande une correction")
        api(f"repos/{self.nom}/issues", methode="POST", title=titre, body=corps, labels=[ETIQUETTE])

    def debloquer(self, numero, raison):
        api(f"repos/{self.nom}/issues/{numero}/comments", methode="POST",
            body=raison)
        api(f"repos/{self.nom}/issues/{numero}", methode="PATCH", state="closed")

    def relancer(self, sha):
        """Relance la CI de main sur ce commit : les jobs en échec, ou tout si elle était verte."""
        for r in self.ci(sha, "push")[1]:
            if not relancable(r):
                print(f"::warning::Le run {r['id']} de main est trop ancien ou déjà relancé trop de fois.")
            elif r["status"] == "completed":
                quoi = "rerun" if r["conclusion"] == "success" else "rerun-failed-jobs"
                api(f"repos/{self.nom}/actions/runs/{r['id']}/{quoi}", methode="POST")

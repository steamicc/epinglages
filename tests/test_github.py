"""Lecture de l'état sur un GitHub simulé : les réponses de l'API sont données par le test."""

import unittest
from datetime import UTC, datetime, timedelta

from epinglages import github
from epinglages.decision import PR
from epinglages.github import Depot, marque

ROBOT = "r[bot]"
TETE, BASE = "a" * 40, "b" * 40


def il_y_a(heures):
    return (datetime.now(UTC) - timedelta(hours=heures)).strftime("%Y-%m-%dT%H:%M:%SZ")


class TestDepot(unittest.TestCase):
    def setUp(self):
        self.reponses, self.ecrits = {}, []
        vrai = github.api
        self.addCleanup(setattr, github, "api", vrai)
        github.api = self.api
        self.depot = Depot("o/d", {"build": "build.yml"}, ROBOT)

    def api(self, chemin, **champs):
        if champs:
            self.ecrits.append((chemin.removeprefix("repos/o/d/"), champs))
            return {}
        trouves = [v for k, v in self.reponses.items() if chemin.startswith("repos/o/d" + k)]
        self.assertTrue(trouves, f"requête inattendue : {chemin}")
        return trouves[0]

    def run_(self, sha, evenement, conclusion, *, suite=1, statut="completed", tentative=1, debut=1, autres=(), age=1):
        self.reponses[f"/actions/workflows/build.yml/runs?head_sha={sha}&event={evenement}"] = {"workflow_runs": [
            {"id": 10, "check_suite_id": suite, "status": statut, "conclusion": conclusion, "run_attempt": tentative,
             "updated_at": il_y_a(debut - 0.1), "run_started_at": il_y_a(debut), "created_at": il_y_a(age)}]}
        for i, (n, c) in enumerate([(suite, conclusion), *autres]):
            self.reponses[f"/check-suites/{n}/check-runs"] = {"check_runs": [
                {"id": i, "name": "build", "status": "completed", "conclusion": c, "check_suite": {"id": n}}]}

    def ouvrir(self, **k):
        commit = {"author": {"login": ROBOT}, "committer": {"login": k.pop("committer", ROBOT)},
                  "parents": [{"sha": BASE}], "commit": {"author": {"email": "r@r"}, "committer": {"email": "r@r", "date": il_y_a(1)}}}
        p = {"number": 7, "mergeable": True, "draft": False, "user": {"login": ROBOT}, "labels": [],
             "auto_merge": None, "head": {"sha": TETE}, "body": marque(versions={"a": "1"}, essais=2, relances=1), **k}
        self.reponses |= {"/pulls?state=open": [p], "/pulls/7/commits": [commit], "/pulls/7": p}

    def test_deux_jobs_homonymes_de_main_ne_sont_pas_confondus(self):
        pr = PR(7, TETE, {}, "rouge", base=BASE, ci_finie=il_y_a(2))
        self.run_(BASE, "push", "failure", autres=[(2, "success")])  # déploiement vert, plus récent
        self.assertEqual(self.depot.main(pr, BASE).ci, "rouge")
        self.run_(BASE, "push", "success", autres=[(2, "failure")])
        self.assertEqual(self.depot.main(pr, BASE).ci, "vert")

    def test_etats_de_main(self):
        pr = PR(7, TETE, {}, "rouge", base=BASE, ci_finie=il_y_a(2))
        self.run_(BASE, "push", "success", debut=1)
        self.assertTrue(self.depot.main(pr, BASE).temoin)
        self.run_(BASE, "push", "success", debut=3)
        self.assertFalse(self.depot.main(pr, BASE).temoin)
        self.assertTrue(self.depot.main(pr, "c" * 40).avance)
        self.run_(BASE, "push", "failure", debut=9, tentative=3)
        m = self.depot.main(pr, BASE)
        self.assertEqual((m.tentatives, m.repos), (3, True))
        # Relance en cours : le check rouge encore visible est celui d'avant.
        self.run_(BASE, "push", "failure", statut="in_progress", tentative=2)
        self.assertEqual(self.depot.main(pr, BASE).ci, "attente")
        self.reponses = {"/actions/workflows/build.yml/runs": {"workflow_runs": []}}
        self.assertEqual(self.depot.main(pr, BASE).ci, "absent")

    def test_main_qui_ne_peut_plus_etre_relance(self):
        pr = PR(7, TETE, {}, "rouge", base=BASE, ci_finie=il_y_a(2))
        for k in ({"age": 24 * 31}, {"tentative": 50}):
            self.run_(BASE, "push", "success", debut=9, **k)
            self.assertTrue(self.depot.main(pr, BASE).temoin)
            self.run_(BASE, "push", "failure", debut=9, **k)
            self.assertEqual(self.depot.main(pr, BASE).tentatives, 3)
            self.depot.relancer(BASE)
            self.assertEqual(self.ecrits, [])

    def test_ci_annulee_n_est_pas_rouge(self):
        for conclusion, attendu in (("cancelled", "annule"), ("startup_failure", "annule"),
                                    ("failure", "rouge"), ("timed_out", "rouge"), ("success", "vert")):
            self.run_(TETE, "pull_request", conclusion)
            self.assertEqual(self.depot.ci(TETE, "pull_request")[0], attendu)

    def test_lecture_de_la_pr(self):
        self.run_(TETE, "pull_request", "failure")
        self.ouvrir(auto_merge={"enabled_by": {"login": ROBOT}})
        pr = self.depot.pr()
        self.assertEqual((pr.ci, pr.essais, pr.relances, pr.base, pr.auto, pr.humaine, pr.perimee),
                         ("rouge", 2, 1, BASE, True, False, False))
        self.assertTrue(pr.ci_finie)

    def test_pr_sans_run_encore(self):
        self.reponses[f"/actions/workflows/build.yml/runs?head_sha={TETE}"] = {"workflow_runs": []}
        self.ouvrir()
        self.assertEqual(self.depot.pr().ci, "attente")

    def test_pr_humaine(self):
        self.run_(TETE, "pull_request", "success")
        for k in ({"committer": "quelqu-un"}, {"committer": "web-flow"}, {"draft": True},
                  {"labels": [{"name": "garder-ouverte"}]}, {"user": {"login": "quelqu-un"}}, {"body": None}):
            with self.subTest(k):
                self.ouvrir(**k)
                self.assertTrue(self.depot.pr().humaine)

    def test_commits_a_l_adresse_propre_du_depot(self):
        self.run_(TETE, "pull_request", "success")
        self.ouvrir()
        commit = self.reponses["/pulls/7/commits"][0]
        commit["author"] = commit["committer"] = None
        self.assertTrue(self.depot.pr().humaine)
        self.depot.courriel = "r@r"
        self.assertFalse(self.depot.pr().humaine)
        commit["commit"]["committer"]["email"] = "quelqu-un@x"
        self.assertTrue(self.depot.pr().humaine)

    def test_fusion_automatique_activee_par_un_humain(self):
        self.run_(TETE, "pull_request", "success")
        self.ouvrir(auto_merge={"enabled_by": {"login": "quelqu-un"}})
        self.assertFalse(self.depot.pr().auto)

    def test_pr_fermee_a_la_main(self):
        def fermee(par, etiquettes=(), fusion=None):
            self.reponses["/pulls?state=closed"] = [{"number": 7, "merged_at": fusion, "user": {"login": ROBOT}}]
            self.reponses["/issues/7"] = {"number": 7, "body": marque(versions={"a": "1"}), "closed_by": {"login": par},
                                          "labels": [{"name": n} for n in etiquettes]}
            return self.depot.refusee()
        self.assertEqual(fermee("quelqu-un"), (7, {"a": "1"}))
        self.assertIsNone(fermee(ROBOT))
        self.assertIsNone(fermee("quelqu-un", ["epinglage-refuse"]))
        self.assertIsNone(fermee("quelqu-un", fusion=il_y_a(1)))

    def test_douter_garde_le_reste_de_la_marque(self):
        self.ouvrir(body="texte \\1 " + marque(versions={"a": "1"}, essais=2, relances=0))
        self.depot.douter(7)
        corps = self.ecrits[0][1]["body"]
        self.assertTrue(corps.startswith("texte \\1 "))
        self.assertEqual(github.lire_marque(corps),
                         {"versions": {"a": "1"}, "essais": 2, "relances": 0, "douteux": True})

    def test_relancer_main_vert_ou_rouge(self):
        for conclusion, attendu in (("success", "rerun"), ("failure", "rerun-failed-jobs")):
            self.ecrits.clear()
            self.run_(BASE, "push", conclusion)
            self.depot.relancer(BASE)
            self.assertEqual(self.ecrits[0][0], f"actions/runs/10/{attendu}")


if __name__ == "__main__":
    unittest.main()

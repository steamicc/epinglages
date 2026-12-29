"""Passages complets sur un vrai dépôt git, avec un GitHub en mémoire."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from epinglages.decision import PR
from epinglages.github import BRANCHE, lire_marque
from epinglages.moteur import preparer, publier


class FauxDepot:
    def __init__(self, distant):
        self.distant, self.ouverte, self.ci, self.bloc, self.fusions = distant, None, "attente", {}, []
        self.rouge_main, self.relances, self.numero = False, 0, 0

    def _tete(self):
        return subprocess.run(["git", "rev-parse", BRANCHE], cwd=self.distant, capture_output=True,
                              text=True, check=True).stdout.strip()

    def pr(self):
        if not self.ouverte:
            return None
        lu = lire_marque(self.ouverte[1])
        return PR(self.numero, self._tete(), lu["versions"], self.ci, lu["essais"])

    def main_rouge(self, sha):
        return self.rouge_main

    def issues(self):
        return dict(self.bloc)

    def bloquer(self, source, version, genre, corps):
        self.bloc[source] = (len(self.bloc) + 100, version, genre)

    def debloquer(self, source, numero):
        del self.bloc[source]

    def proposer(self, numero, titre, corps):
        if not numero:
            self.numero += 1
        self.ouverte, self.ci = (titre, corps), "attente"
        return self.numero

    def fusionner(self, numero):
        self.fusions.append(numero)

    def fermer_pr(self, numero, raison):
        self.ouverte = None

    def relancer(self, sha):
        self.relances += 1


class TestPassages(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.distant, self.clone = self.tmp / "distant.git", self.tmp / "clone"
        self.amont = self.tmp / "amont.json"
        self.sh(self.tmp, "git", "init", "-q", "--bare", "-b", "main", str(self.distant))
        self.sh(self.tmp, "git", "clone", "-q", str(self.distant), str(self.clone))
        self.sh(self.clone, "git", "switch", "-q", "-C", "main")
        for s in "abc":
            (self.clone / s).write_text("1")
        self.sh(self.clone, "git", "add", "-A")
        self.sh(self.clone, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
        self.sh(self.clone, "git", "push", "-q", "origin", "main")
        self.conf = {"titre": "chore(configs): {resume}", "checks": ["build"], "sources": {
            s: {"type": "commande",
                "verifier": f"jq -n --arg a \"$(cat {s})\" --slurpfile v {self.amont} "
                            f"'{{ancienne: $a, nouvelle: $v[0].{s}}}'",
                "appliquer": f"printf %s \"$EPINGLAGE_VERSION\" > {s}; [ \"$EPINGLAGE_VERSION\" != casse ]",
                "apres": "echo \"note $EPINGLAGE_SOURCE\" > \"$EPINGLAGE_NOTE\""}
            for s in "abc"}}
        self.depot = FauxDepot(self.distant)

    def sh(self, ou, *commande):
        return subprocess.run(commande, cwd=ou, check=True, capture_output=True, text=True).stdout.strip()

    def passage(self, **amont):
        self.amont.write_text(json.dumps({"a": "1", "b": "1", "c": "1", **amont}))
        self.sh(self.clone, "git", "fetch", "-q", "origin")
        self.sh(self.clone, "git", "checkout", "-q", "--detach", "origin/main")
        self.sh(self.clone, "git", "reset", "-q", "--hard", "origin/main")
        plan = preparer(str(self.clone), self.conf, self.depot, self.tmp / "t")
        publier(str(self.clone), json.loads(json.dumps(plan)), self.depot, str(self.distant), ("r[bot]", "r@r"))
        return plan

    def fusionner(self):
        self.sh(self.distant, "git", "update-ref", "refs/heads/main", BRANCHE)
        self.sh(self.distant, "git", "branch", "-D", BRANCHE)
        self.depot.ouverte = None

    def contenu(self, ref):
        return {s: self.sh(self.distant, "git", "show", f"{ref}:{s}") for s in "abc"}

    def test_un_lot_un_commit_au_nom_du_robot(self):
        self.passage(a="2", c="3")
        self.assertEqual(self.contenu(BRANCHE), {"a": "2", "b": "1", "c": "3"})
        self.assertEqual(self.sh(self.distant, "git", "rev-list", "--count", f"main..{BRANCHE}"), "1")
        self.assertEqual(self.sh(self.distant, "git", "log", "-1", "--format=%an", BRANCHE), "r[bot]")
        titre, corps = self.depot.ouverte
        self.assertEqual(titre, "chore(configs): 2 versions (a, c)")
        self.assertIn("note a", corps)
        self.assertEqual(self.depot.fusions, [1])

    def test_rien_a_faire_et_ci_en_cours(self):
        self.assertEqual(self.passage()["genre"], "rien")
        self.passage(a="2")
        tete = self.depot.pr().tete
        self.assertEqual(self.passage(a="2", b="2")["genre"], "attendre")
        self.assertEqual(self.depot.pr().tete, tete)

    def test_version_fautive_isolee_puis_debloquee(self):
        amont = {"a": "2", "b": "2", "c": "2"}
        for _ in range(12):
            self.passage(**amont)
            if not self.depot.ouverte:
                break
            if self.contenu(BRANCHE)["b"] == "2":
                self.depot.ci = "rouge"
            else:
                self.fusionner()
        self.assertEqual(self.contenu("main"), {"a": "2", "b": "1", "c": "2"})
        self.assertEqual(self.depot.bloc["b"][1:], ("2", "ci"))
        self.passage(a="2", b="3", c="2")  # version suivante : essayée aussitôt
        self.fusionner()
        self.passage(a="2", b="3", c="2")
        self.assertEqual(self.depot.bloc, {})

    def test_ecriture_en_echec_n_empeche_pas_les_autres(self):
        self.conf["sources"]["b"]["appliquer"] = "echo sale > a; echo x > nouveau; exit 3"
        self.passage(a="2", b="2")
        self.assertEqual(self.contenu(BRANCHE), {"a": "2", "b": "1", "c": "1"})
        self.assertNotIn("nouveau", self.sh(self.distant, "git", "ls-tree", "--name-only", BRANCHE))
        self.assertEqual(self.depot.bloc["b"][2], "ecriture")

    def test_lecture_en_echec_n_empeche_pas_les_autres(self):
        self.conf["sources"]["b"]["verifier"] = "exit 1"
        from epinglages import sources
        self.addCleanup(setattr, sources.time, "sleep", sources.time.sleep)
        sources.time.sleep = lambda _: None
        self.passage(a="2")
        self.assertEqual(self.contenu(BRANCHE)["a"], "2")

    def test_main_rouge_relance_main_sans_bloquer(self):
        self.passage(a="2")
        self.depot.ci, self.depot.rouge_main = "rouge", True
        self.passage(a="2")
        self.assertEqual((self.depot.relances, self.depot.bloc), (1, {}))

    def test_branche_bougee_entre_temps_poussee_refusee(self):
        self.passage(a="2")
        self.depot.ci = "rouge"
        self.amont.write_text(json.dumps({"a": "2", "b": "1", "c": "1"}))
        self.sh(self.clone, "git", "checkout", "-q", "--detach", "origin/main")
        plan = preparer(str(self.clone), self.conf, self.depot, self.tmp / "t")
        self.sh(self.distant, "git", "update-ref", f"refs/heads/{BRANCHE}", "main")
        with self.assertRaises(RuntimeError):
            publier(str(self.clone), plan, self.depot, str(self.distant), ("r", "r@r"))


if __name__ == "__main__":
    unittest.main()

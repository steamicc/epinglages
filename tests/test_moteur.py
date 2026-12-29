"""Passages complets sur un vrai dépôt git, avec un GitHub en mémoire."""

import base64
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from epinglages import sources
from epinglages.decision import PR, Main
from epinglages.github import BRANCHE, lire_marque
from epinglages.moteur import preparer, publier, titre_du_lot
from epinglages.textes import LANGUES


class FauxDepot:
    def __init__(self, distant):
        self.distant, self.ouverte, self.ci, self.bloc, self.fusions = distant, None, "attente", {}, []
        self.etat_main, self.relances, self.numero = Main("vert", temoin=True), 0, 0
        self.humaine = self.auto = False
        self.fermee, self.notees, self.laissees = None, [], []

    def _git(self, *args):
        return subprocess.run(["git", *args], cwd=self.distant, capture_output=True, text=True,
                              check=True).stdout.strip()

    def tete_main(self):
        return self._git("rev-parse", "main")

    def pr(self):
        if not self.ouverte:
            return None
        lu = lire_marque(self.ouverte[1])
        return PR(self.numero, self._git("rev-parse", BRANCHE), lu["versions"], self.ci, lu["essais"],
                  lu["relances"], lu.get("douteux", False), humaine=self.humaine, auto=self.auto,
                  base=self._git("rev-parse", f"{BRANCHE}^"))

    def refusee(self):
        return None if self.fermee is None or self.fermee[0] in self.notees else self.fermee

    def noter_refus(self, numero):
        self.notees.append(numero)

    def laisser(self, numero):
        self.laissees.append(numero)

    def douter(self, numero):
        titre, corps = self.ouverte
        self.ouverte = titre, corps.replace('"relances"', '"douteux": true, "relances"')

    def main(self, pr, tete):
        return self.etat_main

    def issues(self):
        return dict(self.bloc)

    def bloquer(self, source, version, genre, titre, corps, attend=None):
        self.corps = titre, corps
        self.bloc[source] = (len(self.bloc) + 100, version, genre, attend or {})

    def debloquer(self, numero, raison):
        self.bloc = {s: b for s, b in self.bloc.items() if b[0] != numero}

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
        self.addCleanup(setattr, sources.time, "sleep", sources.time.sleep)
        sources.time.sleep = lambda _: None
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.distant, self.clone = self.tmp / "distant.git", self.tmp / "clone"
        self.amont = self.tmp / "amont.json"
        self.sh(self.tmp, "git", "init", "-q", "--bare", "-b", "main", str(self.distant))
        self.sh(self.tmp, "git", "clone", "-q", str(self.distant), str(self.clone))
        self.sh(self.tmp, "git", "init", "-q", "-b", "main", str(self.tmp / "publication"))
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

    def preparer(self, **amont):
        self.amont.write_text(json.dumps({"a": "1", "b": "1", "c": "1", **amont}))
        return json.loads(json.dumps(preparer(
            str(self.clone), self.conf, self.depot, str(self.distant), self.tmp / "t")))

    def publier(self, plan):
        # Un autre dossier, sans rien de ce que la préparation a laissé.
        publier(str(self.tmp / "publication"), plan, self.depot, str(self.distant), ("r[bot]", "r@r"))

    def passage(self, **amont):
        plan = self.preparer(**amont)
        self.publier(plan)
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

    def test_depot_en_anglais_et_commit_signe(self):
        self.conf |= {"langue": "en", "signature": True}
        self.conf["sources"]["b"]["appliquer"] = "echo {raison}; exit 3"
        self.passage(a="2", b="2")
        self.assertIn("Upstream versions to pin.", self.depot.ouverte[1])
        self.assertTrue(self.sh(self.distant, "git", "log", "-1", "--format=%B", BRANCHE).endswith(
            "- a: 1 -> 2\n\nSigned-off-by: r[bot] <r@r>"))
        titre, corps = self.depot.corps
        self.assertEqual(titre, "Pin blocked: b 2")
        self.assertIn("{raison}", corps)
        self.assertIn("To unblock", corps)

    def test_memes_textes_dans_les_deux_langues(self):
        champs = [{k: set(re.findall(r"{(\w+)}", v)) for k, v in t.items()} for t in LANGUES.values()]
        self.assertEqual(champs[0], champs[1])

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
        self.assertEqual(self.depot.bloc["b"][1:3], ("2", "ci"))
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
        self.passage(a="2")
        self.assertEqual(self.contenu(BRANCHE)["a"], "2")

    def test_main_rouge_relance_main_puis_rejoue_la_pr(self):
        self.passage(a="2")
        self.depot.ci, self.depot.etat_main = "rouge", Main("rouge")
        self.passage(a="2")
        self.assertEqual((self.depot.relances, self.depot.bloc), (1, {}))
        self.assertTrue(self.depot.pr().douteux)
        self.depot.etat_main = Main("vert", temoin=True)
        plan = self.passage(a="2")
        self.assertEqual((plan["genre"], self.depot.pr().essais, self.depot.pr().douteux), ("proposer", 1, False))

    def test_panne_de_ci_signalee_puis_issue_fermee(self):
        self.passage(a="2")
        self.depot.ci, self.depot.etat_main = "rouge", Main("rouge", tentatives=3)
        self.passage(a="2")
        self.assertEqual(self.depot.bloc["*"][1:3], ("main-rouge", "alerte"))
        self.depot.ci = "vert"
        self.passage(a="2")
        self.assertEqual(self.depot.bloc, {})

    def test_branche_bougee_entre_temps_rien_n_est_ecrase(self):
        self.passage(a="2")
        self.depot.ci = "rouge"
        plan = self.preparer(a="2")
        self.sh(self.distant, "git", "update-ref", f"refs/heads/{BRANCHE}", "main")
        self.depot.pr = lambda: PR(1, "b" * 40, {"a": "2"}, "attente")
        self.publier(plan)
        self.assertEqual(self.contenu(BRANCHE)["a"], "1")

    def test_pr_fusionnee_pendant_la_preparation_pas_proposee_deux_fois(self):
        self.passage(a="2")
        self.fusionner()  # le clone est resté à l'ancien main
        plan = self.preparer(a="2", b="2")
        self.assertEqual([e["source"] for e in plan["lot"]], ["b"])
        self.publier(plan)
        self.assertEqual(self.contenu(BRANCHE), {"a": "2", "b": "2", "c": "1"})

    def test_pr_fusionnee_entre_les_deux_etapes(self):
        self.passage(a="2")
        self.depot.ci = "rouge"
        plan = self.preparer(a="2")
        self.fusionner()
        self.publier(plan)
        self.assertIsNone(self.depot.ouverte)

    def test_reprise_par_un_humain_pendant_la_preparation(self):
        self.passage(a="2")
        self.depot.ci = "rouge"
        plan = self.preparer(a="2")
        tete, self.depot.humaine = self.depot.pr().tete, True
        self.publier(plan)
        self.assertEqual(self.depot.pr().tete, tete)

    def test_pr_laissee_a_un_humain_perd_la_fusion_automatique(self):
        self.passage(a="2")
        self.depot.humaine = self.depot.auto = True
        self.passage(a="2")
        self.assertEqual(self.depot.laissees, [1])

    def test_pr_fermee_a_la_main_refuse_ses_versions(self):
        self.passage(a="2", b="2")
        self.depot.fermee, self.depot.ouverte = (1, {"a": "2", "b": "2"}), None
        self.passage(a="2", b="2", c="2")
        self.assertEqual({s: b[1:3] for s, b in self.depot.bloc.items()},
                         {"a": ("2", "refus"), "b": ("2", "refus")})
        self.assertEqual(self.contenu(BRANCHE), {"a": "1", "b": "1", "c": "2"})
        self.fusionner()
        del self.depot.bloc["b"]  # issue fermée à la main : b seule est reprise
        self.passage(a="2", b="2", c="2")
        self.assertEqual(self.contenu(BRANCHE), {"a": "1", "b": "2", "c": "2"})

    def test_source_qui_touche_aux_workflows_ecartee(self):
        self.conf["sources"]["a"]["appliquer"] = "mkdir -p .github/workflows; echo x > .github/workflows/x.yml"
        self.passage(a="2", b="2")
        self.assertEqual(self.contenu(BRANCHE), {"a": "1", "b": "2", "c": "1"})
        self.assertEqual(self.depot.bloc["a"][1:3], ("2", "ecriture"))

    def test_correctif_qui_touche_aux_workflows_refuse_a_la_publication(self):
        plan = self.preparer(a="2")
        (self.clone / ".github").mkdir()
        (self.clone / ".github" / "x").write_text("x")
        self.sh(self.clone, "git", "add", "-A")
        plan["correctif"] = base64.b64encode(subprocess.run(
            ["git", "diff", "--cached", "--binary", plan["base"]], cwd=self.clone, capture_output=True,
            check=True).stdout).decode()
        with self.assertRaisesRegex(RuntimeError, "refusé"):
            self.publier(plan)
        self.assertIsNone(self.depot.ouverte)

    def rejouer(self, fautif, passages=30, **amont):
        """Passages successifs ; fautif(contenu de la branche) dit si la CI est rouge. Rend le nombre de PR."""
        for _ in range(passages):
            self.passage(**amont)
            if self.depot.ouverte:
                if fautif(self.contenu(BRANCHE)):
                    self.depot.ci = "rouge"
                else:
                    self.fusionner()
        return self.depot.numero

    def test_release_incomplete_n_efface_pas_le_blocage(self):
        vrai = sources.Commande.lire

        def lire(source):
            vrai(source)
            source.incomplete = "3" if source.nom == "a" else ""
        self.addCleanup(setattr, sources.Commande, "lire", vrai)
        sources.Commande.lire = lire
        self.assertEqual(self.rejouer(lambda c: c["a"] == "2", a="2"), 1)
        self.assertEqual(self.depot.bloc["a"][1:3], ("2", "ci"))

    def test_version_qui_en_attendait_une_autre_reprise_une_fois(self):
        def fautif(c):
            return c["a"] == "2" or (c["b"] == "2" and c["a"] == "1")
        self.rejouer(fautif, a="2", b="2")
        self.assertEqual(self.contenu("main"), {"a": "1", "b": "1", "c": "1"})
        self.rejouer(fautif, a="3", b="2")
        self.assertEqual(self.contenu("main"), {"a": "3", "b": "2", "c": "1"})
        self.assertEqual(self.depot.bloc, {})

    def test_version_vraiment_fautive_reprise_une_seule_fois(self):
        def fautif(c):
            return c["b"] == "2"
        self.rejouer(fautif, a="2", b="2")
        nombre = self.depot.numero
        for v in "3456":
            self.rejouer(fautif, passages=10, a=v, b="2")
        self.assertEqual(self.depot.bloc["b"][1:], ("2", "ci", {}))
        self.assertLessEqual(self.depot.numero - nombre, 5)

    def test_panne_de_lecture_ne_ferme_pas_la_pr(self):
        self.passage(a="2")
        self.depot.ci = "annule"
        self.conf["sources"]["a"]["verifier"] = "exit 1"
        self.assertEqual(self.passage(a="2")["genre"], "attendre")
        self.assertIsNotNone(self.depot.ouverte)

    def test_preparation_refaite_apres_un_echec_d_ecriture(self):
        self.conf["preparation"] = f"echo x >> {self.tmp}/npm"
        self.conf["sources"]["a"]["appliquer"] = "exit 1"
        self.passage(a="2", b="2")
        self.assertEqual((self.tmp / "npm").read_text().split(), ["x", "x"])

    def test_fichiers_binaires_crlf_et_supprimes_transmis(self):
        self.conf["sources"]["a"]["appliquer"] = r"printf '\0\377\r\n' > image; printf 'x\r\n' > a; rm b"
        self.passage(a="2")
        lu = subprocess.run(["git", "show", f"{BRANCHE}:image"], cwd=self.distant, capture_output=True, check=True)
        self.assertEqual(lu.stdout, b"\0\xff\r\n")
        self.assertEqual(self.sh(self.distant, "git", "ls-tree", "--name-only", BRANCHE).split(), ["a", "c", "image"])

    def test_preparation_lancee_seulement_s_il_y_a_a_ecrire(self):
        self.conf["preparation"] = f"echo x >> {self.tmp}/npm"
        self.assertFalse(self.passage()["agir"])
        self.assertFalse((self.tmp / "npm").exists())
        self.assertTrue(self.passage(a="2")["agir"])
        self.assertTrue((self.tmp / "npm").exists())
        self.assertFalse(self.passage(a="2")["agir"])

    def test_version_illisible_n_ouvre_pas_d_issue(self):
        plan = self.preparer(a="::error::gh api HTTP 503")
        self.assertEqual((plan["lot"], plan["echecs"]), ([], {}))

    def test_titre_trop_long_garde_le_nom_de_la_source(self):
        lot = [{"source": "paquets", "nouvelle": "board-connection 0.22.6, docusaurus-steami 0.17.4"}]
        self.assertEqual(titre_du_lot({"titre": "chore(configs): épingler {resume}"}, lot),
                         "chore(configs): épingler paquets")


if __name__ == "__main__":
    unittest.main()

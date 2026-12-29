import unittest

from epinglages.decision import PR, decider


def pr(versions, ci="rouge", **k):
    return PR(7, "a" * 40, versions, ci, **k)


class TestDecider(unittest.TestCase):
    def test_tout_part_dans_un_seul_lot(self):
        a = decider({"a": "1", "b": "2"}, {})
        self.assertEqual((a.genre, a.sources), ("proposer", ["a", "b"]))

    def test_rien_en_retard(self):
        self.assertEqual(decider({}, {}).genre, "rien")

    def test_version_bloquee_ignoree_mais_pas_la_suivante(self):
        self.assertEqual(decider({"a": "1"}, {"a": "1"}).genre, "rien")
        self.assertEqual(decider({"a": "2"}, {"a": "1"}).sources, ["a"])

    def test_ci_en_cours_attend_meme_si_une_release_arrive(self):
        self.assertEqual(decider({"a": "2", "b": "1"}, {}, pr({"a": "1"}, "attente")).genre, "attendre")

    def test_ci_jamais_finie_refaite(self):
        a = decider({"a": "1"}, {}, pr({"a": "1"}, "attente", perimee=True))
        self.assertEqual((a.genre, a.essais), ("proposer", 2))

    def test_verte_fusionne_et_conflit_refaite(self):
        self.assertEqual(decider({"a": "1"}, {}, pr({"a": "1"}, "vert")).genre, "fusionner")
        a = decider({"a": "1", "b": "1"}, {}, pr({"a": "1"}, "vert", conflit=True))
        self.assertEqual((a.genre, a.sources), ("proposer", ["a"]))

    def test_pr_d_un_humain_intouchee(self):
        self.assertEqual(decider({"a": "1"}, {}, pr({"a": "1"}, humaine=True, conflit=True)).genre, "attendre")

    def test_main_rouge_ne_bloque_personne(self):
        a = decider({"a": "1"}, {}, pr({"a": "1"}, essais=2), main_rouge=True)
        self.assertEqual((a.genre, a.bloquer), ("relancer-main", {}))

    def test_seule_un_nouvel_essai_puis_bloquee(self):
        a = decider({"a": "1", "b": "1"}, {}, pr({"a": "1"}))
        self.assertEqual((a.sources, a.essais, a.bloquer), (["a"], 2, {}))
        a = decider({"a": "1", "b": "1"}, {}, pr({"a": "1"}, essais=2))
        self.assertEqual((a.genre, a.sources, a.bloquer), ("proposer", ["b"], {"a": "1"}))
        a = decider({"a": "1"}, {}, pr({"a": "1"}, essais=2))
        self.assertEqual((a.genre, a.bloquer), ("rien", {"a": "1"}))

    def test_seule_mais_depassee_repart_a_la_nouvelle_version(self):
        a = decider({"a": "2"}, {}, pr({"a": "1"}, essais=2))
        self.assertEqual((a.sources, a.essais, a.bloquer), (["a"], 1, {}))

    def simuler(self, sources, fautives):
        """Rejoue passages et CI jusqu'au repos ; rend (épinglées, bloquées, nombre de CI)."""
        retard, bloquees, ouverte, ci = {s: "1" for s in sources}, {}, None, 0
        for _ in range(200):
            action = decider(retard, bloquees, ouverte)
            bloquees.update(action.bloquer)
            if action.genre == "proposer":
                self.assertTrue(action.sources)
                ci += 1
                rouge = any(set(f) <= set(action.sources) | (set(sources) - set(retard)) for f in fautives)
                ouverte = pr({s: "1" for s in action.sources}, "rouge" if rouge else "vert", essais=action.essais)
            elif action.genre == "fusionner":
                for s in ouverte.versions:
                    del retard[s]
                ouverte = None
            else:
                return set(sources) - set(retard), bloquees, ci
        self.fail("ne converge pas")

    def test_toute_fautive_est_isolee_et_les_autres_passent(self):
        tous = list("abcdefgh")
        for f in tous:
            with self.subTest(f):
                ok, bloquees, ci = self.simuler(tous, [f])
                self.assertEqual(ok, set(tous) - {f})
                self.assertEqual(bloquees, {f: "1"})
                self.assertLessEqual(ci, 13)

    def test_lot_courant_isole_en_peu_de_ci(self):
        for f in "abc":
            self.assertLessEqual(self.simuler("abc", [f])[2], 7)

    def test_deux_versions_incompatibles_entre_elles_une_seule_bloquee(self):
        ok, bloquees, _ = self.simuler(list("abcd"), [("b", "d")])
        self.assertEqual(len(ok), 3)
        self.assertEqual(list(bloquees), ["d"])

    def test_toutes_fautives(self):
        ok, bloquees, _ = self.simuler(list("abc"), ["a", "b", "c"])
        self.assertEqual((ok, set(bloquees)), (set(), set("abc")))


if __name__ == "__main__":
    unittest.main()

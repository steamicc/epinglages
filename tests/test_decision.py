import unittest

from epinglages.decision import PR, Main, decider

VERT = Main("vert", temoin=True)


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

    def test_verte_fusionne_et_conflit_refaite(self):
        self.assertEqual(decider({"a": "1"}, {}, pr({"a": "1"}, "vert")).genre, "fusionner")
        a = decider({"a": "1", "b": "1"}, {}, pr({"a": "1"}, "vert", conflit=True))
        self.assertEqual((a.genre, a.sources), ("proposer", ["a"]))

    def test_conflit_garde_les_essais_des_memes_versions_seulement(self):
        self.assertEqual(decider({"a": "1"}, {}, pr({"a": "1"}, essais=2, conflit=True)).essais, 2)
        self.assertEqual(decider({"a": "2"}, {}, pr({"a": "1"}, essais=2, conflit=True)).essais, 1)

    def test_pr_d_un_humain_intouchee_et_fusion_automatique_retiree(self):
        self.assertEqual(decider({"a": "1"}, {}, pr({"a": "1"}, humaine=True, conflit=True)).genre, "attendre")
        self.assertEqual(decider({"a": "1"}, {}, pr({"a": "1"}, "vert", humaine=True, auto=True)).genre, "laisser")

    # --- CI sans verdict ---

    def test_ci_annulee_ou_jamais_finie_refaite_sans_accuser(self):
        for k in ({"ci": "annule"}, {"ci": "attente", "perimee": True}):
            a = decider({"a": "1", "b": "1"}, {}, pr({"a": "1", "b": "1"}, essais=1, **k))
            self.assertEqual((a.genre, a.sources, a.essais, a.relances), ("proposer", ["a", "b"], 1, 1))

    def test_ci_sans_verdict_signalee_puis_espacee(self):
        a = decider({"a": "1"}, {}, pr({"a": "1"}, "annule", relances=3))
        self.assertEqual((a.genre, a.alerte), ("attendre", "sans-verdict"))
        a = decider({"a": "1"}, {}, pr({"a": "1"}, "annule", relances=3, perimee=True))
        self.assertEqual((a.genre, a.alerte, a.bloquer), ("proposer", "sans-verdict", {}))

    # --- main rouge ---

    def test_main_rouge_ne_bloque_personne(self):
        a = decider({"a": "1"}, {}, pr({"a": "1"}, essais=2), Main("rouge"))
        self.assertEqual((a.genre, a.bloquer), ("relancer-main", {}))

    def test_main_rouge_essaie_la_version_qui_peut_le_reparer(self):
        a = decider({"b": "1", "a": "2"}, {}, pr({"b": "1"}), Main("rouge"))
        self.assertEqual((a.genre, a.sources, a.essais), ("proposer", ["b", "a"], 1))
        a = decider({"a": "2"}, {}, pr({"a": "1"}), Main("rouge"))
        self.assertEqual((a.genre, a.sources), ("proposer", ["a"]))

    def test_main_rouge_et_avance_refait_le_lot_sur_le_nouveau_main(self):
        a = decider({"a": "1"}, {}, pr({"a": "1"}, essais=2), Main("rouge", avance=True))
        self.assertEqual((a.genre, a.essais, a.bloquer), ("proposer", 2, {}))

    def test_main_reste_rouge_signale_puis_relance_de_loin_en_loin(self):
        a = decider({"a": "1"}, {}, pr({"a": "1"}), Main("rouge", tentatives=3))
        self.assertEqual((a.genre, a.alerte), ("attendre", "main-rouge"))
        a = decider({"a": "1"}, {}, pr({"a": "1"}), Main("rouge", tentatives=3, repos=True))
        self.assertEqual((a.genre, a.alerte), ("relancer-main", "main-rouge"))

    def test_main_en_cours_attend(self):
        self.assertEqual(decider({"a": "1"}, {}, pr({"a": "1"}, essais=2), Main("attente")).genre, "attendre")

    def test_main_redevenu_vert_rejoue_la_pr_avant_de_l_accuser(self):
        a = decider({"a": "1"}, {}, pr({"a": "1"}, essais=2, douteux=True), VERT)
        self.assertEqual((a.genre, a.sources, a.essais, a.bloquer), ("proposer", ["a"], 2, {}))

    # --- isolement ---

    def test_seule_un_nouvel_essai_puis_main_relance_puis_bloquee(self):
        a = decider({"a": "1", "b": "1"}, {}, pr({"a": "1"}), VERT)
        self.assertEqual((a.sources, a.essais, a.bloquer), (["a"], 2, {}))
        a = decider({"a": "1", "b": "1"}, {}, pr({"a": "1"}, essais=2), Main("vert"))
        self.assertEqual((a.genre, a.bloquer), ("relancer-main", {}))
        a = decider({"a": "1", "b": "1"}, {}, pr({"a": "1"}, essais=2), VERT)
        self.assertEqual((a.genre, a.sources, a.essais, a.bloquer), ("proposer", ["a"], 3, {}))
        a = decider({"a": "1", "b": "1"}, {}, pr({"a": "1"}, essais=3), Main("vert"))
        self.assertEqual((a.genre, a.sources, a.bloquer), ("proposer", ["b"], {"a": "1"}))
        a = decider({"a": "1"}, {}, pr({"a": "1"}, essais=3), Main("vert"))
        self.assertEqual((a.genre, a.bloquer), ("rien", {"a": "1"}))

    def test_depot_sans_ci_sur_main(self):
        self.assertEqual(decider({"a": "1"}, {}, pr({"a": "1"}, essais=2), Main("absent")).essais, 3)
        self.assertEqual(decider({"a": "1"}, {}, pr({"a": "1"}, essais=3), Main("absent")).bloquer, {"a": "1"})

    def test_seule_mais_depassee_laisse_passer_les_autres(self):
        a = decider({"a": "2"}, {}, pr({"a": "1"}, essais=2), VERT)
        self.assertEqual((a.sources, a.essais, a.bloquer), (["a"], 1, {}))
        self.assertEqual(decider({"a": "2", "b": "1"}, {}, pr({"a": "1"}), VERT).sources, ["b"])

    def simuler(self, sources, fautives, panne=0):
        """Rejoue passages et CI jusqu'au repos ; rend (épinglées, bloquées, nombre de CI de PR).
        panne : nombre de premières CI, de PR ou de main, rouges sans raison."""
        retard, bloquees, ouverte, main, ci, heure = {s: "1" for s in sources}, {}, None, Main("vert"), 0, 0
        for _ in range(300):
            a = decider(retard, bloquees, ouverte, main)
            bloquees.update(a.bloquer)
            if a.genre == "proposer":
                self.assertTrue(a.sources)
                ci, heure, main = ci + 1, heure + 1, Main(main.ci, main.tentatives)
                rouge = heure <= panne or any(
                    set(f) <= set(a.sources) | (set(sources) - set(retard)) for f in fautives)
                ouverte = pr({s: "1" for s in a.sources}, "rouge" if rouge else "vert", essais=a.essais)
            elif a.genre == "relancer-main":
                heure += 1
                if main.ci == "rouge":
                    ouverte.douteux = True
                main = Main("rouge" if heure <= panne else "vert", main.tentatives + 1, temoin=True)
            elif a.genre == "attendre":
                main.repos = True
            elif a.genre == "fusionner":
                for s in ouverte.versions:
                    del retard[s]
                ouverte, main = None, Main("vert")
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
                self.assertLessEqual(ci, 14)

    def test_lot_courant_isole_en_peu_de_ci(self):
        for f in "abc":
            self.assertLessEqual(self.simuler("abc", [f])[2], 8)

    def test_deux_versions_incompatibles_entre_elles_une_seule_bloquee(self):
        ok, bloquees, _ = self.simuler(list("abcd"), [("b", "d")])
        self.assertEqual(len(ok), 3)
        self.assertEqual(list(bloquees), ["d"])

    def test_toutes_fautives(self):
        ok, bloquees, _ = self.simuler(list("abc"), ["a", "b", "c"])
        self.assertEqual((ok, set(bloquees)), (set(), set("abc")))

    def test_panne_passagere_ne_bloque_personne(self):
        for panne in range(1, 16):
            with self.subTest(panne=panne):
                ok, bloquees, _ = self.simuler(list("abcde"), [], panne)
                self.assertEqual((ok, bloquees), (set("abcde"), {}))


if __name__ == "__main__":
    unittest.main()

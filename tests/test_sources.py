import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from epinglages import sources


class TestReleaseIncomplete(unittest.TestCase):
    def lire(self, *releases):
        """releases : (version, âge en jours, archive présente)."""
        with tempfile.TemporaryDirectory() as t:
            Path(t, "x.json").write_text(json.dumps({"version": "v1.0"}))
            vrai = sources.lancer
            self.addCleanup(setattr, sources, "lancer", vrai)
            sources.lancer = lambda *a, **k: json.dumps([
                {"tag_name": "s-" + v, "draft": False, "prerelease": False, "assets": [{"name": "z"}] if ok else [],
                 "published_at": (datetime.now(UTC) - timedelta(days=j)).isoformat()} for v, j, ok in releases])
            s = sources.Release("x", {"depot": "o/d", "fichier": "x.json", "archive": "z", "prefixe": "s-"}, t, t)
            return s.en_retard(), s.nouvelle, s.incomplete

    def test_recente_attendue_ancienne_signalee(self):
        self.assertEqual(self.lire(("v1.1", 1, False), ("v1.0", 9, True)), (False, "v1.0", ""))
        self.assertEqual(self.lire(("v1.2", 1, False), ("v1.1", 4, False), ("v1.0", 9, True)),
                         (False, "v1.0", "v1.1"))

    def test_suivante_complete_efface_l_alerte(self):
        self.assertEqual(self.lire(("v1.2", 1, True), ("v1.1", 4, False)), (True, "v1.2", ""))

    def test_aucune_complete(self):
        self.assertEqual(self.lire(("v1.1", 4, False), ("v0.9", 40, False)), (False, "", "v1.1"))


class TestNpmDossier(unittest.TestCase):
    def monter(self, conf, sous_dossier):
        """Monte le paquet p dans un dépôt simulé ; rend les dossiers où npm a écrit ou vérifié."""
        with tempfile.TemporaryDirectory() as t:
            dossier = Path(t, sous_dossier)
            dossier.mkdir(exist_ok=True)
            paquet_json = dossier / "package.json"
            paquet_json.write_text(json.dumps({"dependencies": {"@o/p": "1.0.0"}}))
            appels = []

            def lancer(commande, *, dossier=None, **_):
                if commande[1] == "view":
                    return "1.1.0\n"
                appels.append((commande[1], Path(dossier).relative_to(t).as_posix()))
                if commande[1] == "install":
                    paquet_json.write_text(json.dumps({"dependencies": {"@o/p": "1.1.0"}}))
                return ""

            self.addCleanup(setattr, sources, "lancer", sources.lancer)
            sources.lancer = lancer
            s = sources.Npm("x", {"depot": "o/d", "workflow": "w", "paquets": ["@o/p"], **conf}, t, Path(t, "tmp"))
            s.verifier_provenance = lambda *_: None
            self.assertTrue(s.en_retard())
            s.appliquer()
            return s.nouvelle, appels

    def test_racine_par_defaut(self):
        self.assertEqual(self.monter({}, "."), ("p 1.1.0", [("install", "."), ("audit", ".")]))

    def test_sous_dossier(self):
        self.assertEqual(self.monter({"dossier": "page"}, "page"),
                         ("p 1.1.0", [("install", "page"), ("audit", "page")]))


if __name__ == "__main__":
    unittest.main()

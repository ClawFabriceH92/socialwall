"""Validation de config.json : les entrées invalides ne doivent plus crasher."""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402


def normalize(raw: dict) -> dict:
    return config.normalize(raw, log=lambda _m: None)


class ConfigValidation(unittest.TestCase):
    def test_services_null_ne_plante_pas(self):
        cfg = normalize({"services": None})
        self.assertEqual(len(cfg["services"]), len(config.DEFAULT_CONFIG["services"]))

    def test_services_non_liste_retombe_sur_les_defauts(self):
        cfg = normalize({"services": ["LinkedIn"]})
        self.assertTrue(all(isinstance(s, dict) for s in cfg["services"]))
        self.assertEqual(len(cfg["services"]), len(config.DEFAULT_CONFIG["services"]))

    def test_service_sans_url_ignore(self):
        cfg = normalize({"services": [{"name": "Test"}], "window": [1400, 980]})
        self.assertNotIn("Test", [s["name"] for s in cfg["services"]])

    def test_service_url_javascript_refusee(self):
        cfg = normalize({"services": [{"name": "Test", "url": "javascript:alert(1)"}]})
        self.assertNotIn("Test", [s["name"] for s in cfg["services"]])

    def test_service_valide_conserve(self):
        cfg = normalize(
            {
                "services": [
                    {
                        "name": "Test",
                        "url": "https://exemple.test/messages",
                        "ua": "desktop",
                        "on": False,
                        "allowed_hosts": ["auth.exemple.test"],
                    }
                ]
            }
        )
        service = next(s for s in cfg["services"] if s["name"] == "Test")
        self.assertEqual(service["ua"], "desktop")
        self.assertFalse(service["on"])
        self.assertEqual(service["allowed_hosts"], ["auth.exemple.test"])

    def test_doublon_de_nom_ignore(self):
        cfg = normalize(
            {
                "services": [
                    {"name": "X", "url": "https://x.com/messages", "on": True},
                    {"name": "x", "url": "https://exemple.test/", "on": True},
                ]
            }
        )
        self.assertEqual([s["name"] for s in cfg["services"]].count("X"), 1)
        self.assertNotIn("x", [s["name"] for s in cfg["services"]])

    def test_largeur_bornee(self):
        self.assertEqual(normalize({"column_width": 1200})["column_width"], 900)
        self.assertEqual(normalize({"column_width": 10})["column_width"], 220)
        self.assertEqual(normalize({"column_width": "abc"})["column_width"], 400)

    def test_zoom_borne(self):
        self.assertEqual(normalize({"zoom": 9})["zoom"], 1.5)
        self.assertEqual(normalize({"zoom": 0.1})["zoom"], 0.5)
        self.assertEqual(normalize({"zoom": "NaN"})["zoom"], 0.9)

    def test_window_invalide(self):
        self.assertEqual(normalize({"window": [1400]})["window"], [1400, 980])
        self.assertEqual(normalize({"window": ["a", "b"]})["window"], [1400, 980])
        self.assertEqual(normalize({"window": [99999999, 1]})["window"], [10000, 400])

    def test_service_supprime_ne_revient_pas_active(self):
        cfg = normalize(
            {"services": [{"name": "Instagram", "url": "https://www.instagram.com/", "on": True}]}
        )
        par_nom = {s["name"]: s for s in cfg["services"]}
        self.assertIn("LinkedIn", par_nom)
        self.assertFalse(par_nom["LinkedIn"]["on"])

    def test_service_connu_herite_des_domaines_par_defaut(self):
        cfg = normalize(
            {"services": [{"name": "Gmail", "url": "https://mail.google.com/", "on": True}]}
        )
        gmail = next(s for s in cfg["services"] if s["name"] == "Gmail")
        self.assertIn("google.com", gmail["allowed_hosts"])

    def test_exemple_synchronise_avec_les_defauts(self):
        """config.example.json doit rester le reflet exact de DEFAULT_CONFIG."""
        exemple = json.loads(
            (Path(__file__).resolve().parent.parent / "config.example.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(exemple, config.DEFAULT_CONFIG)

    def test_fichier_illisible_retombe_sur_les_defauts(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text("{ pas du json", encoding="utf-8")
            cfg = config.load_config(path, log=lambda _m: None)
            self.assertEqual(len(cfg["services"]), len(config.DEFAULT_CONFIG["services"]))

    def test_aller_retour_sur_disque(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            cfg = config.normalize({"column_width": 500, "window": [1000, 700]})
            self.assertTrue(config.save_config(path, cfg, log=lambda _m: None))
            relu = config.load_config(path, log=lambda _m: None)
            self.assertEqual(relu["column_width"], 500)
            self.assertEqual(relu["window"], [1000, 700])
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["column_width"], 500)

    def test_dossier_lecture_seule_signale_echec(self):
        if os.geteuid() == 0:
            self.skipTest("root ignore les permissions de dossier")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            os.chmod(tmp, stat.S_IRUSR | stat.S_IXUSR)
            try:
                self.assertFalse(config.save_config(path, config.DEFAULT_CONFIG))
            finally:
                os.chmod(tmp, stat.S_IRWXU)


if __name__ == "__main__":
    unittest.main()

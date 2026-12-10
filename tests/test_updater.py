"""Mise à jour : empreinte SHA256 obligatoire, plateforme, bornes d'extraction."""
from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import updater  # noqa: E402


def make_zip(path: Path, names=("SocialWall.exe", "_internal/data.bin"), size: int = 32) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name in names:
            z.writestr(name, b"x" * size)
    return path


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Versions(unittest.TestCase):
    def test_is_newer(self):
        self.assertTrue(updater.is_newer("1.1.3", "v1.1.4"))
        self.assertFalse(updater.is_newer("1.1.3", "v1.1.3"))
        self.assertFalse(updater.is_newer("1.1.3", "1.1.2"))


class Assets(unittest.TestCase):
    RELEASE = {
        "tag_name": "v9.9.9",
        "assets": [
            {
                "name": "SocialWall-Windows.zip",
                "browser_download_url": "https://github.com/x/y/releases/download/v9/SocialWall-Windows.zip",
            },
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": "https://github.com/x/y/releases/download/v9/SHA256SUMS.txt",
            },
        ],
    }

    def test_hors_windows_aucune_archive(self):
        with mock.patch.object(updater.sys, "platform", "linux"):
            self.assertIsNone(updater.pick_asset(self.RELEASE, Path("/tmp")))

    def test_windows_choisit_le_zip(self):
        with mock.patch.object(updater.sys, "platform", "win32"):
            asset = updater.pick_asset(self.RELEASE, Path("/tmp"))
        self.assertEqual(asset[0], "SocialWall-Windows.zip")

    def test_asset_absent_retourne_none(self):
        with mock.patch.object(updater.sys, "platform", "win32"):
            self.assertIsNone(updater.pick_asset({"assets": []}, Path("/tmp")))

    def test_url_non_https_refusee(self):
        with self.assertRaises(RuntimeError):
            updater._check_download_url("http://github.com/x.zip")
        with self.assertRaises(RuntimeError):
            updater._check_download_url("https://evil.example/x.zip")

    def test_sommes_parsees(self):
        name = "SocialWall-Windows.zip"
        digest = "a" * 64
        texte = f"deadbeef  autre.zip\n{digest}  {name}\n"
        self.assertEqual(updater.parse_sums(texte, name), digest)
        self.assertIsNone(updater.parse_sums(texte, "absent.zip"))
        self.assertEqual(updater.parse_sums(f"{digest.upper()} *{name}", name), digest)


class Stage(unittest.TestCase):
    def test_hash_correct_extrait(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = make_zip(Path(tmp) / "update.zip")
            root = updater.stage(archive, sha256(archive))
            try:
                self.assertTrue((root / "SocialWall.exe").exists())
            finally:
                updater.cleanup([root.parent])

    def test_hash_incorrect_refuse_sans_extraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = make_zip(Path(tmp) / "update.zip")
            with self.assertRaises(RuntimeError):
                updater.stage(archive, "0" * 64)

    def test_empreinte_vide_refusee(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = make_zip(Path(tmp) / "update.zip")
            with self.assertRaises(RuntimeError):
                updater.stage(archive, "")

    def test_archive_sans_exe_refusee(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = make_zip(Path(tmp) / "update.zip", names=("socialwall.py",))
            with self.assertRaises(RuntimeError):
                updater.stage(archive, sha256(archive))

    def test_bombe_zip_refusee(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = make_zip(Path(tmp) / "update.zip", size=4096)
            with self.assertRaises(RuntimeError):
                updater.stage(archive, sha256(archive), max_uncompressed=1024)

    def test_chemin_absolu_refuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "update.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("SocialWall.exe", b"x")
                z.writestr("../evade.txt", b"x")
            with self.assertRaises(RuntimeError):
                updater.stage(archive, sha256(archive))


class Apply(unittest.TestCase):
    def test_apply_hors_windows_refuse(self):
        with mock.patch.object(updater.sys, "platform", "linux"):
            with self.assertRaises(RuntimeError):
                updater.apply(Path("/tmp/x"), Path("/tmp"))


if __name__ == "__main__":
    unittest.main()

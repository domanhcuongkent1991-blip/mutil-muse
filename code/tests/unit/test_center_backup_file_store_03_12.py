"""Sao luu bao phu file_store_dir ngoai data/center (03/12)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pc" / "center"))
import backup_runner


class TestBackupFileStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.center = self.root / "data" / "center"
        self.center.mkdir(parents=True)
        (self.center / "events.jsonl").write_text("{}\n")
        self.backup_dir = self.root / "bk"

    def _set_file_store_dir(self, value):
        config_dir = self.root / "ui-config"
        config_dir.mkdir(parents=True, exist_ok=True)
        (config_dir / "center.json").write_text(json.dumps(
            {"file_store_dir": value}))

    def test_external_file_store_copied_and_verified(self):
        external = self.root / "kho-ngoai"
        external.mkdir()
        (external / "f-0123456789ab").write_bytes(b"noi dung file")
        (external / "f-0123456789ab.meta.json").write_text("{}")
        self._set_file_store_dir(str(external))
        result = backup_runner.backup(
            self.root, backup_dir=self.backup_dir)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["file_store"], "external")
        dest = Path(result["dest"])
        # Bo cuc cu giu nguyen: file cua data/center o goc ban sao luu.
        self.assertTrue((dest / "events.jsonl").is_file())
        copied = dest / "file-store-external" / "f-0123456789ab"
        self.assertEqual(copied.read_bytes(), b"noi dung file")
        marker = json.loads(
            (dest / "FILE_STORE_SOURCE.json").read_text())
        self.assertEqual(marker["file_store_dir"], str(external))
        self.assertTrue(backup_runner.verify(dest)["ok"])

    def test_default_no_config_unchanged(self):
        result = backup_runner.backup(
            self.root, backup_dir=self.backup_dir)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["file_store"], "default")
        dest = Path(result["dest"])
        self.assertFalse((dest / "file-store-external").exists())
        self.assertTrue(backup_runner.verify(dest)["ok"])

    def test_inside_center_not_duplicated(self):
        files_dir = self.center / "files"
        files_dir.mkdir()
        (files_dir / "f-0123456789ab").write_bytes(b"x")
        self._set_file_store_dir(str(files_dir))
        result = backup_runner.backup(
            self.root, backup_dir=self.backup_dir)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["file_store"], "inside_center")
        dest = Path(result["dest"])
        self.assertTrue((dest / "files" / "f-0123456789ab").is_file())
        self.assertFalse((dest / "file-store-external").exists())
        self.assertTrue(backup_runner.verify(dest)["ok"])

    def test_missing_external_fails_loud_without_pruning(self):
        self.backup_dir.mkdir(parents=True)
        old_names = []
        for i in range(8):
            old = self.backup_dir / ("center-20260101-00000%d" % i)
            old.mkdir()
            (old / "events.jsonl").write_text("{}\n")
            old_names.append(old.name)
        self._set_file_store_dir(str(self.root / "khong-co"))
        result = backup_runner.backup(
            self.root, backup_dir=self.backup_dir)
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"], "file_store_dir_missing")
        dest = Path(result["dest"])
        # Phan data/center van chep + kiem duoc, ban cu khong bi don.
        self.assertTrue(backup_runner.verify(dest)["ok"])
        for name in old_names:
            self.assertTrue((self.backup_dir / name).is_dir(), name)


if __name__ == "__main__":
    unittest.main()


class TestConfiguredBackupDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        center = self.root / "data" / "center"
        center.mkdir(parents=True)
        (center / "events.jsonl").write_text("{}\n")

    def _set_config(self, data):
        config_dir = self.root / "ui-config"
        config_dir.mkdir(parents=True, exist_ok=True)
        (config_dir / "center.json").write_text(json.dumps(data))

    def test_backup_uses_configured_dir(self):
        chosen = self.root / "sao-luu-rieng"
        chosen.mkdir()
        self._set_config({"backup_dir": str(chosen)})
        result = backup_runner.backup(self.root)
        self.assertTrue(result["ok"], result)
        self.assertTrue(
            Path(result["dest"]).is_relative_to(chosen))

    def test_relative_backup_dir_ignored(self):
        self._set_config({"backup_dir": "tuong-doi"})
        self.assertEqual(
            backup_runner._configured_backup_dir(self.root), "")

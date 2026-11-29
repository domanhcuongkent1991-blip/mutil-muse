import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))

from center_manifest import build_entry, verify_manifest  # noqa: E402


class TestCenterManifest(unittest.TestCase):
    def test_verify_reports_match_drift_missing_extra(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("x=1\n", encoding="utf-8")
            (root / "b.py").write_text("y=2\n", encoding="utf-8")
            (root / "extra.py").write_text("z=3\n", encoding="utf-8")
            manifest = {
                "entries": [
                    build_entry(root, "a.py", "muse", "muse"),
                    {"path": "b.py", "sha256": "0" * 64, "scope": "muse", "environment": "muse"},
                    {"path": "c.py", "sha256": "1" * 64, "scope": "pc", "environment": "pc"},
                ],
                "extra_scan": ["*.py"],
            }
            result = verify_manifest(root, manifest)
            self.assertEqual(result["matched"], ["a.py"])
            self.assertEqual([d["path"] for d in result["drift"]], ["b.py"])
            self.assertEqual(result["missing"], ["c.py"])
            self.assertEqual(result["extra"], ["extra.py"])
            self.assertFalse(result["ok"])

    def test_build_entry_rejects_bad_scope(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("x=1\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                build_entry(root, "a.py", "unknown", "muse")


if __name__ == "__main__":
    unittest.main()

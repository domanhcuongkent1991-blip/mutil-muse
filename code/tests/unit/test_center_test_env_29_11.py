import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))

from center_test_env import classify_test_file, matrix_from_manifest  # noqa: E402


class TestCenterTestEnv(unittest.TestCase):
    def test_classify_ui_and_pc_and_muse(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ui = root / "test_ui_app.py"
            ui.write_text("import unittest\n", encoding="utf-8")
            pc = root / "test_center_t3e.py"
            pc.write_text("import unittest\n", encoding="utf-8")
            muse = root / "test_center_outbox.py"
            muse.write_text("import unittest\n", encoding="utf-8")
            self.assertEqual(classify_test_file(ui), "ui")
            self.assertEqual(classify_test_file(pc), "pc")
            self.assertEqual(classify_test_file(muse), "muse")

    def test_matrix_groups_by_environment(self):
        manifest = {"entries": [
            {"path": "tests/unit/test_a.py", "environment": "muse"},
            {"path": "tests/unit/test_b.py", "environment": "pc"},
            {"path": "muse-side/center_outbox.py", "environment": "muse"},
        ]}
        matrix = matrix_from_manifest(manifest)
        self.assertEqual(matrix["muse"], ["tests/unit/test_a.py"])
        self.assertEqual(matrix["pc"], ["tests/unit/test_b.py"])


if __name__ == "__main__":
    unittest.main()

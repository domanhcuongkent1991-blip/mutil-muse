"""Phân loại bài kiểm thử theo môi trường chạy.

Môi trường: muse (cây tài khoản Muse), pc (cây PC đầy đủ),
ui (chỉ cây có pc/ui), shared (chạy mọi cây).
Quy tắc mặc định dựa trên tên file và dấu hiệu import pc.ui;
manifest có thể ghi đè bằng trường environment.
"""

from pathlib import Path

ENVIRONMENTS = {"muse", "pc", "ui", "shared", "integration", "slow"}


def classify_test_file(path):
    path = Path(path)
    name = path.name
    if name.startswith("test_ui_"):
        return "ui"
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        text = ""
    if "from pc.ui" in text or "import pc.ui" in text or "pc/ui" in text:
        return "ui"
    if name == "test_center_t3e.py":
        return "pc"
    if "pc.gateway" in text or "pc.sync_receiver" in text:
        return "pc"
    return "muse"


def matrix_from_manifest(manifest):
    matrix = {env: [] for env in sorted(ENVIRONMENTS)}
    for entry in manifest.get("entries", []):
        path = entry.get("path", "")
        if "/test_" not in path and not Path(path).name.startswith("test_"):
            continue
        env = entry.get("environment") or "muse"
        if env not in matrix:
            env = "muse"
        matrix[env].append(path)
    return matrix

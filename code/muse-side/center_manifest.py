"""Bảng kê khai chuẩn theo phạm vi cây và môi trường kiểm thử.

Mỗi mục gồm: path, sha256, scope (muse/pc/shared/audit-only),
environment (muse/pc/ui/shared/integration/slow).
Bộ kiểm lệch chỉ báo khớp/lệch/thiếu/thừa, không tự sửa file.
"""

import hashlib
import json
from pathlib import Path

SCOPES = {"muse", "pc", "shared", "audit-only"}
ENVIRONMENTS = {"muse", "pc", "ui", "shared", "integration", "slow"}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_entry(root, rel_path, scope, environment):
    if scope not in SCOPES:
        raise ValueError("scope khong hop le: %s" % scope)
    if environment not in ENVIRONMENTS:
        raise ValueError("environment khong hop le: %s" % environment)
    path = Path(root) / rel_path
    return {
        "path": rel_path,
        "sha256": sha256_file(path),
        "scope": scope,
        "environment": environment,
    }


def verify_manifest(root, manifest):
    root = Path(root)
    matched, drift, missing = [], [], []
    seen = set()
    for entry in manifest.get("entries", []):
        rel = entry["path"]
        seen.add(rel)
        path = root / rel
        if not path.is_file():
            missing.append(rel)
            continue
        actual = sha256_file(path)
        if actual == entry["sha256"]:
            matched.append(rel)
        else:
            drift.append({"path": rel, "expected": entry["sha256"], "actual": actual})
    extra = []
    for pattern in manifest.get("extra_scan", []):
        for path in sorted(root.glob(pattern)):
            if path.is_file():
                rel = str(path.relative_to(root))
                if rel not in seen:
                    extra.append(rel)
    return {
        "total": len(manifest.get("entries", [])),
        "matched": matched,
        "drift": drift,
        "missing": missing,
        "extra": extra,
        "ok": not drift and not missing,
    }


def load_manifest(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))

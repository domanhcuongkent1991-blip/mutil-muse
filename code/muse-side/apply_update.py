"""Ap goi cap nhat co kiem chung (Dot 6, 28/11): kiem ma bam truoc
khi chep, sao luu file cu, chep de, bien dich, bao cao. Lech ma
bam = dung, khong chep file nao."""
import hashlib
import py_compile
import shutil
from pathlib import Path


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def apply(files, backup_dir):
    """files: list (nguon, dich, ma_bam_chuan)."""
    for src, _dst, expected in files:
        if _sha256(src) != expected:
            return {"ok": False, "error": "hash_mismatch", "file": str(src)}
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    for src, dst, _expected in files:
        dst = Path(dst)
        if dst.exists():
            shutil.copy2(dst, backup_dir / dst.name)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        py_compile.compile(str(dst), doraise=True)
    return {"ok": True, "applied": len(files)}

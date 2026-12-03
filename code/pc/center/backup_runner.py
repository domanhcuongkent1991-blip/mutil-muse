"""Sao luu kho trung tam (Dot 3 HUB-05, 28/11).

Sao chep data/center vao ~/multibot/backups/center-YYYYmmdd-HHMMSS,
giu 7 ban gan nhat, ghi SHA256SUMS de kiem toan ven. Chay bang
systemd timer center-backup (hang ngay).

(03/12) Neu ui-config/center.json dat file_store_dir nam NGOAI
data/center, sao chep kem thu muc do vao
<ban sao luu>/file-store-external va ghi FILE_STORE_SOURCE.json
(ghi duong dan goc) de khoi phuc tay biet chep tro lai dau.
file_store_dir nam trong data/center (ke ca mac dinh center/files)
thi ban sao luu data/center da bao phu, khong chep trung. Ban sao
luu cu (khong co thu muc kem) van verify/khoi phuc nhu truoc; bo
cuc phan data/center trong ban sao luu khong doi.
"""
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

KEEP = 7
EXTERNAL_SUBDIR = "file-store-external"
SOURCE_MARKER = "FILE_STORE_SOURCE.json"


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _configured_backup_dir(root):
    """(03/12) Doc backup_dir tu ui-config/center.json: thu muc
    sao luu chu nhan tu chon. Thieu/hong/khong phai duong dan
    tuyet doi -> "" (mac dinh ~/multibot/backups)."""
    try:
        data = json.loads(
            (Path(root) / "ui-config" / "center.json").read_text(
                encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if isinstance(data, dict):
        value = data.get("backup_dir")
        if isinstance(value, str) and value.strip() \
                and Path(value.strip()).is_absolute():
            return value.strip()
    return ""


def _configured_file_store_dir(root):
    """Doc file_store_dir tu ui-config/center.json.

    Doc truc tiep file cau hinh (khong import center_store) de
    backup_runner doc lap voi kho trung tam. Thieu file, file hong
    hoac gia tri khong phai chuoi -> "" (thu muc mac dinh), cung
    cach load_center_config xu ly cau hinh thieu/hong.
    """
    try:
        data = json.loads(
            (Path(root) / "ui-config" / "center.json").read_text(
                encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if isinstance(data, dict):
        value = data.get("file_store_dir")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _is_within(path, parent):
    """True neu path bang parent hoac nam trong parent (da resolve)."""
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
    except ValueError:
        return False
    return True


def backup(root, backup_dir=None, now=None):
    root = Path(root)
    src = root / "data" / "center"
    if not src.is_dir():
        return {"ok": False, "error": "no_center_data"}
    now = now or datetime.now(timezone.utc)
    if backup_dir:
        dest_root = Path(backup_dir)
    elif _configured_backup_dir(root):
        dest_root = Path(_configured_backup_dir(root))
    else:
        dest_root = Path.home() / "multibot" / "backups"
    dest = dest_root / ("center-" + now.strftime("%Y%m%d-%H%M%S"))
    shutil.copytree(src, dest)
    # (03/12) Bao phu thu muc luu file tuy chon ngoai data/center.
    error = None
    file_store = "default"
    configured = _configured_file_store_dir(root)
    if configured:
        custom = Path(configured)
        if not custom.is_absolute():
            # center.json chi nhan duong dan tuyet doi luc luu; neu
            # bi sua tay thanh tuong doi thi tinh tu root cho xac
            # dinh, khong phu thuoc thu muc lam viec cua timer.
            custom = root / custom
        if _is_within(custom, src):
            file_store = "inside_center"
        elif _is_within(src, custom):
            # Thu muc tuy chon chua ca data/center: chep kem se
            # trung toan bo kho trung tam, bao loi ro thay vi chep.
            error = "file_store_dir_contains_center"
        elif _is_within(custom, dest_root) \
                or _is_within(dest_root, custom):
            # Chep kem se tu chep ban sao luu vao chinh no.
            error = "file_store_dir_overlaps_backup"
        elif not custom.is_dir():
            error = "file_store_dir_missing"
        elif (dest / EXTERNAL_SUBDIR).exists() \
                or (dest / SOURCE_MARKER).exists():
            error = "file_store_backup_name_collision"
        else:
            shutil.copytree(custom, dest / EXTERNAL_SUBDIR)
            (dest / SOURCE_MARKER).write_text(json.dumps({
                "file_store_dir": str(custom),
                "backup_subdir": EXTERNAL_SUBDIR,
                "restore": "chep file-store-external/* tro lai "
                           "file_store_dir",
            }, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8")
            file_store = "external"
    sums = []
    for path in sorted(dest.rglob("*")):
        if path.is_file():
            sums.append("%s  %s" % (_sha256(path),
                                    path.relative_to(dest)))
    (dest / "SHA256SUMS").write_text("\n".join(sums) + "\n",
                                     encoding="utf-8")
    if error is not None:
        # Ban sao luu nay chua day du (thieu kho file tuy chon):
        # bao loi va KHONG don ban cu, de khong day ban day du hon
        # ra khoi 7 ban giu lai. Phan data/center da chep + sums
        # van dung duoc.
        return {"ok": False, "error": error, "dest": str(dest),
                "files": len(sums), "file_store": file_store}
    old = sorted(dest_root.glob("center-20*"))
    for stale in old[:-KEEP]:
        shutil.rmtree(stale, ignore_errors=True)
    return {"ok": True, "dest": str(dest), "files": len(sums),
            "file_store": file_store}


def verify(dest):
    dest = Path(dest)
    bad = []
    for line in (dest / "SHA256SUMS").read_text(
            encoding="utf-8").splitlines():
        digest, rel = line.split("  ", 1)
        if _sha256(dest / rel) != digest:
            bad.append(rel)
    return {"ok": not bad, "bad": bad}


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    root = argv[0] if argv else "."
    result = backup(root)
    print(result)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

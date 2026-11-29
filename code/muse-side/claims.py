"""Claim nguyên tử + lease + heartbeat phía Muse — ``01`` §4.

Bố cục (1 thư mục claims chung, khóa logic là ``event_key``)::

    claims/<event_key>.json        # file claim (O_CREAT|O_EXCL)
    claims/<event_key>.heartbeat   # file heartbeat cạnh file claim

GHI CHÚ LỆCH TÊN FILE: DESIGN.md §5 viết
``claims/<bot_id>__<event_key>.json`` — nhưng ``event_key`` theo DESIGN
§6 đã là ``<bot_id>__<event_id>`` nên viết đúng §5 sẽ nhân đôi bot_id.
Module này dùng ``<event_key>.json`` (không nhân đôi); heartbeat là
file ``.heartbeat`` cạnh file claim như nhiệm vụ giao.

Luật lease (mẫu đã chứng minh của cầu nối Telegram): claim CHỈ hết hạn
khi CẢ file claim VÀ file heartbeat đều cũ quá 15 phút. Việc dài
>~5 phút: heartbeat mỗi ~5 phút (touch file heartbeat).

Claim theo thứ tự seq: chỉ claim tin cũ nhất chưa claim của lane —
:func:`select_oldest_unclaimed` nhận danh sách ĐÃ sắp xếp theo seq và
trả về ứng viên đầu tiên chưa bị giữ.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
from muse_common import ensure_dir, now_epoch
from shared import ids

LEASE_SECONDS = 900  # 15 phút (01 §4)
HEARTBEAT_INTERVAL_SECONDS = 300  # ~5 phút cho việc dài (01 §4)


def claims_dir(root):
    return ensure_dir(Path(root) / "claims")


def claim_path(root, event_key):
    return claims_dir(root) / ("%s.json" % ids.sanitize_filename(event_key))


def heartbeat_path(root, event_key):
    return claims_dir(root) / (
        "%s.heartbeat" % ids.sanitize_filename(event_key)
    )


def _file_age_seconds(path, now):
    try:
        return now - os.path.getmtime(path)
    except OSError:
        return None


def is_expired(root, event_key, now=None):
    """True khi claim đã hết hạn: CẢ 2 file đều cũ quá lease.

    Không có file claim -> False (không có gì để hết hạn). Không có
    file heartbeat -> tuổi heartbeat tính bằng tuổi file claim.
    """
    now = now_epoch() if now is None else now
    cpath = claim_path(root, event_key)
    if not cpath.exists():
        return False
    claim_age = _file_age_seconds(cpath, now)
    if claim_age is None:
        return False
    hpath = heartbeat_path(root, event_key)
    hb_age = _file_age_seconds(hpath, now)
    if hb_age is None:
        hb_age = claim_age
    return claim_age > LEASE_SECONDS and hb_age > LEASE_SECONDS


def is_claimed(root, event_key, now=None):
    """True khi đang có claim CÒN HẠN (người khác đang giữ)."""
    cpath = claim_path(root, event_key)
    if not cpath.exists():
        return False
    return not is_expired(root, event_key, now=now)


def claim(root, bot_id, event_key, holder, now=None):
    """Giữ 1 việc nguyên tử. Thắng -> True; đã có người giữ -> False.

    Người thua đứng ngoài hoàn toàn: không gửi, không ack. Claim hết
    hạn thì được tiếp quản (xóa file cũ rồi tạo lại bằng O_EXCL).
    ``holder`` là chuỗi định danh người giữ (vd ``pid:...``) — không
    chứa secret.
    """
    ids.validate_bot_id(bot_id)
    if not isinstance(event_key, str) or not event_key:
        raise ValueError("event_key phải là chuỗi không rỗng")
    now = now_epoch() if now is None else now
    cpath = claim_path(root, event_key)
    payload = json.dumps(
        {
            "event_key": event_key,
            "bot_id": bot_id,
            "holder": str(holder),
            "claimed_at": now,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    for _attempt in range(2):
        try:
            fd = os.open(cpath, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if is_expired(root, event_key, now=now):
                _remove_claim_files(root, event_key)
                continue
            return False
        try:
            os.write(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
        return True
    return False


def _remove_claim_files(root, event_key):
    for path in (claim_path(root, event_key), heartbeat_path(root, event_key)):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError:
            pass


def heartbeat(root, event_key, now=None):
    """Gia hạn lease: ghi/touch file heartbeat. Trả về False nếu không
    có file claim (không heartbeat cho việc không ai giữ)."""
    now = now_epoch() if now is None else now
    if not claim_path(root, event_key).exists():
        return False
    hpath = heartbeat_path(root, event_key)
    try:
        fd = os.open(hpath, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, json.dumps({"heartbeat_at": now}).encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        return False
    # Đặt mtime đúng thời điểm heartbeat (kể cả khi `now` được tiêm).
    try:
        os.utime(hpath, (now, now))
    except OSError:
        pass
    return True


def release(root, event_key):
    """Bỏ giữ: xóa file claim + heartbeat. Trả về True nếu đã có claim."""
    existed = claim_path(root, event_key).exists()
    _remove_claim_files(root, event_key)
    return existed


def ack(root, event_key):
    """Ack 1 việc: bỏ giữ (xóa claim + heartbeat).

    Ledger ``done`` do caller ghi — ack ở đây chỉ là bỏ giữ, để
    dispatcher/worker quyết chặng sổ sách.
    """
    return release(root, event_key)


def select_oldest_unclaimed(candidates, is_claimed_fn=None):
    """Chọn tin cũ nhất chưa claim trong danh sách ĐÃ sắp xếp theo seq.

    ``candidates``: list các dict có khóa ``event_key`` (đã sắp xếp
    theo seq tăng dần — hàm này KHÔNG tự sắp xếp, caller chịu trách
    nhiệm). ``is_claimed_fn``: hàm nhận event_key -> bool; mặc định
    cần caller truyền vào (hàm này không biết ``root``).
    Trả về dict ứng viên hoặc None.
    """
    if is_claimed_fn is None:
        raise ValueError("cần truyền is_claimed_fn")
    for item in candidates:
        event_key = item.get("event_key") if isinstance(item, dict) else None
        if event_key and not is_claimed_fn(event_key):
            return item
    return None


def list_claims(root, now=None):
    """Liệt kê mọi claim: [{event_key, claim_age, heartbeat_age,
    expired}] — dùng cho boot-scan của dispatcher."""
    now = now_epoch() if now is None else now
    out = []
    directory = Path(root) / "claims"
    if not directory.is_dir():
        return out
    for path in sorted(directory.glob("*.json")):
        event_key = path.name[: -len(".json")]
        hb = directory / ("%s.heartbeat" % event_key)
        claim_age = _file_age_seconds(path, now)
        hb_age = _file_age_seconds(hb, now)
        if hb_age is None:
            hb_age = claim_age
        out.append(
            {
                "event_key": event_key,
                "claim_age": claim_age,
                "heartbeat_age": hb_age,
                "expired": (
                    claim_age is not None
                    and hb_age is not None
                    and claim_age > LEASE_SECONDS
                    and hb_age > LEASE_SECONDS
                ),
            }
        )
    return out


def holder_of(root, event_key):
    """Đọc nội dung file claim (dict) hoặc None nếu không có/hỏng."""
    try:
        with open(claim_path(root, event_key), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None

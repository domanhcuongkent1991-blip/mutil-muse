"""Sổ giao hàng + send_log + thư chết phía Muse — ``01`` §5, SPEC F13.

Bố cục (riêng/bot)::

    delivery/<bot_id>/queue.json    # chỉ giữ thư CHƯA gửi xong
    delivery/<bot_id>/send_log.jsonl # bằng chứng gửi (thành công/thất
                                     # bại) — KHÔNG chứa nội dung tin
    delivery/<bot_id>/dead.jsonl     # thư chết
    delivery/<bot_id>/send_locks/<delivery_id>.lock  # khóa O_EXCL

Luật (mẫu đã chứng minh của cầu nối Telegram, theo đúng ``01`` §5):

- Ghi vào queue TRƯỚC khi gửi. Gửi xong -> ghi send_log kèm
  ``message_id`` nền tảng trả về (``null`` nếu không có — không giả
  định), rồi mới xóa khỏi queue.
- Lịch retry 30s→2m→10m→1h→4h CHỈ cho RETRYABLE_NETWORK /
  RATE_LIMITED; tối đa 6 lần thử TÍNH CẢ lần đầu trong 24h.
- PERMANENT (và TOKEN_INVALID / CHAT_GONE — không thuộc diện retry)
  -> thư chết ngay sau 1 lần thử.
- UNKNOWN -> 1 lần thử lại sau 60s (SUY LUẬN), vẫn UNKNOWN thì chết.
- Quá 24h -> chết + báo (caller báo; hàm này trả về lý do chết).
- Chunk: mỗi chunk là 1 dòng delivery riêng, chung ``group_id`` (1
  lệnh gửi gốc); retry/chết tính theo từng chunk.
- Khóa chống trùng khi gửi lại: file khóa nguyên tử (O_EXCL) theo
  ``delivery_id`` + kiểm tra send_log. Kiểm tra send_log một mình
  không đủ (race 2 tiến trình cùng kiểm tra cùng lúc).

Queue.json chứa TOÀN VĂN (cần payload để gửi lại — như cầu nối), quyền
600. send_log/dead.jsonl CHỈ chứa metadata (không nội dung tin).
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import uuid
from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
from muse_common import (
    append_jsonl,
    atomic_write_json,
    ensure_dir,
    epoch_to_iso,
    now_epoch,
    read_json,
)
from shared import ids
from shared.errors import ErrorClass

BACKOFF_SECONDS = [30, 120, 600, 3600, 14400]  # 30s, 2m, 10m, 1h, 4h
MAX_ATTEMPTS = 6  # TÍNH CẢ lần đầu
MAX_AGE_SECONDS = 24 * 3600
UNKNOWN_RETRY_SECONDS = 60  # SUY LUẬN (01 §5 / DESIGN §7)

RETRYABLE_CLASSES = frozenset(
    [ErrorClass.RETRYABLE_NETWORK, ErrorClass.RATE_LIMITED]
)

# Khóa gửi giữ tối đa 10 phút (SUY LUẬN): quá hạn thì tiến trình khác
# được phép tiếp quản (tránh khóa mồ côi khi tiến trình chết giữa lần
# gửi). Dài hơn mọi timeout gửi trong hệ thống.
SEND_LOCK_LEASE_SECONDS = 600


def delivery_dir(root, bot_id):
    ids.validate_bot_id(bot_id)
    return ensure_dir(Path(root) / "delivery" / bot_id)


def queue_path(root, bot_id):
    return delivery_dir(root, bot_id) / "queue.json"


def send_log_path(root, bot_id):
    return delivery_dir(root, bot_id) / "send_log.jsonl"


def dead_path(root, bot_id):
    return delivery_dir(root, bot_id) / "dead.jsonl"


def _queue_lock_path(root, bot_id):
    return delivery_dir(root, bot_id) / "queue.lock"


@contextlib.contextmanager
def _queue_lock(root, bot_id):
    """Khóa flock cho chu trình đọc-sửa-ghi queue.json (mẫu cầu nối:
    không khóa thì 2 tiến trình ghi đè nhau, mất thư lặng lẽ)."""
    fd = os.open(_queue_lock_path(root, bot_id), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def load_queue(root, bot_id):
    """Đọc queue (list các entry). File hỏng -> cách ly + trả rỗng
    (không lặng lẽ coi như rỗng — ghi cảnh báo ra stderr)."""
    path = queue_path(root, bot_id)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        try:
            bad = path.with_name(
                "queue.json.corrupt-%d" % int(now_epoch())
            )
            path.replace(bad)
            print(
                "delivery queue corrupt, quarantined as %s" % bad,
                flush=True,
            )
        except OSError:
            pass
        return []
    return data if isinstance(data, list) else []


def _save_queue_unlocked(root, bot_id, entries):
    atomic_write_json(queue_path(root, bot_id), entries)


def save_queue(root, bot_id, entries):
    with _queue_lock(root, bot_id):
        _save_queue_unlocked(root, bot_id, entries)


def new_delivery_id():
    return uuid.uuid4().hex


def new_group_id():
    return uuid.uuid4().hex


def enqueue(root, bot_id, chat_id, kind, text=None, caption=None,
            local_path=None, file_url=None, reply_to_message_id=None,
            thread_id=None, group_id=None, delivery_id=None, now=None,
            event_key=None, retry_of=None):
    """Ghi 1 dòng delivery TRƯỚC khi gửi. Trả về entry đã ghi.

    ``attempts`` = số lần đã thử (0 lúc mới ghi). ``next_retry_ts``
    lúc mới ghi đặt ở tương lai gần theo lease gửi (mẫu cầu nối) để
    retry-runner không vớ lấy entry mà người tạo đang gửi dở; người
    tạo gửi trực tiếp không qua kiểm tra due.

    ``retry_of`` (NS-02, T3m): reply_key của thư chết gốc khi entry
    này là lần gửi lại do chủ nhân bấm tay; None với tin thường.
    """
    ids.validate_bot_id(bot_id)
    now = now_epoch() if now is None else now
    entry = {
        "delivery_id": delivery_id or new_delivery_id(),
        "group_id": group_id or new_group_id(),
        "bot_id": bot_id,
        "chat_id": str(chat_id),
        "kind": kind,
        "text": text,
        "caption": caption,
        "local_path": local_path,
        "file_url": file_url,
        "reply_to_message_id": reply_to_message_id,
        "thread_id": thread_id,
        "event_key": event_key,
        "retry_of": retry_of,
        "created_ts": now,
        "created_at": epoch_to_iso(now),
        "attempts": 0,
        "next_retry_ts": now + SEND_LOCK_LEASE_SECONDS,
        "last_error_class": None,
        "last_error": None,
    }
    with _queue_lock(root, bot_id):
        entries = load_queue(root, bot_id)
        entries.append(entry)
        _save_queue_unlocked(root, bot_id, entries)
    return dict(entry)


def get_entry(root, bot_id, delivery_id):
    for entry in load_queue(root, bot_id):
        if entry.get("delivery_id") == delivery_id:
            return dict(entry)
    return None


def _remove_unlocked(root, bot_id, delivery_id):
    entries = [e for e in load_queue(root, bot_id) if e.get("delivery_id") != delivery_id]
    _save_queue_unlocked(root, bot_id, entries)


def remove_entry(root, bot_id, delivery_id):
    with _queue_lock(root, bot_id):
        _remove_unlocked(root, bot_id, delivery_id)


def _update_unlocked(root, bot_id, entry):
    entries = load_queue(root, bot_id)
    for index, existing in enumerate(entries):
        if existing.get("delivery_id") == entry.get("delivery_id"):
            entries[index] = entry
            break
    else:
        entries.append(entry)
    _save_queue_unlocked(root, bot_id, entries)


def update_entry(root, bot_id, entry):
    with _queue_lock(root, bot_id):
        _update_unlocked(root, bot_id, entry)


def append_send_log(root, bot_id, delivery_id, status, message_id=None,
                    error_class=None, group_id=None, kind=None, at=None,
                    chunk_index=None):
    """Ghi 1 dòng bằng chứng gửi. ``status``: "sent"|"failed".
    KHÔNG ghi nội dung tin — chỉ id + trạng thái + phân loại lỗi."""
    if status not in ("sent", "failed"):
        raise ValueError("status send_log phải là sent|failed")
    row = {
        "delivery_id": delivery_id,
        "group_id": group_id,
        "kind": kind,
        "status": status,
        "message_id": message_id,
        "error_class": (
            error_class.value
            if isinstance(error_class, ErrorClass)
            else error_class
        ),
        "at": epoch_to_iso(now_epoch()) if at is None else at,
    }
    if chunk_index is not None:
        row["chunk_index"] = chunk_index
    append_jsonl(send_log_path(root, bot_id), row)
    return row


def was_sent(root, bot_id, delivery_id):
    """True nếu send_log đã có dòng "sent" cho delivery_id này.

    Dùng TRƯỚC khi gửi lại sau lỗi/timeout (lần đầu có thể đã tới).
    """
    path = send_log_path(root, bot_id)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(row, dict)
            and row.get("delivery_id") == delivery_id
            and row.get("status") == "sent"
        ):
            return True
    return False


def move_to_dead(root, bot_id, entry, reason, now=None):
    """Chuyển 1 entry sang dead.jsonl (chỉ metadata, không nội dung
    tin) + xóa khỏi queue. Ghi dead thất bại -> giữ nguyên trong
    queue (không mất dấu). Trả về True nếu đã chuyển."""
    now = now_epoch() if now is None else now
    dead_row = {
        "delivery_id": entry.get("delivery_id"),
        "group_id": entry.get("group_id"),
        "bot_id": bot_id,
        "chat_id": entry.get("chat_id"),
        "kind": entry.get("kind"),
        "attempts": entry.get("attempts"),
        "created_ts": entry.get("created_ts"),
        "dead_reason": reason,
        "dead_ts": now,
        "dead_at": epoch_to_iso(now),
        "last_error_class": entry.get("last_error_class"),
    }
    try:
        append_jsonl(dead_path(root, bot_id), dead_row)
    except OSError:
        return False
    remove_entry(root, bot_id, entry.get("delivery_id"))
    return True


def next_retry_delay(attempts_made, error_class):
    """Độ trễ (giây) trước lần thử kế tiếp, hoặc None nếu phải chết.

    ``attempts_made`` = số lần ĐÃ thử (tính cả lần vừa thất bại).
    Lịch retry chỉ cho RETRYABLE; UNKNOWN được 1 lần sau 60s; còn
    lại chết ngay. Hết 6 lần thử hoặc hết lịch -> None (chết).
    """
    if attempts_made >= MAX_ATTEMPTS:
        return None
    if error_class in RETRYABLE_CLASSES:
        index = attempts_made - 1  # lần 1 -> BACKOFF[0] = 30s
        if 0 <= index < len(BACKOFF_SECONDS):
            return BACKOFF_SECONDS[index]
        return None
    if error_class == ErrorClass.UNKNOWN:
        if attempts_made == 1:
            return UNKNOWN_RETRY_SECONDS
        return None
    return None


def mark_failed(root, bot_id, delivery_id, error_class, now=None,
                not_before_ts=None):
    """Ghi nhận 1 lần gửi thất bại, áp luật retry/chết.

    Trả về {"outcome": "retry"|"dead", "entry": ..., "reason": ...}.
    ``not_before_ts`` (tùy chọn): không retry trước mốc này (vd: hết
    backoff 429 của Sender).
    """
    now = now_epoch() if now is None else now
    with _queue_lock(root, bot_id):
        entries = load_queue(root, bot_id)
        target = None
        for entry in entries:
            if entry.get("delivery_id") == delivery_id:
                target = entry
                break
        if target is None:
            return {"outcome": "dead", "entry": None, "reason": "not_queued"}
        target["attempts"] = int(target.get("attempts") or 0) + 1
        target["last_error_class"] = (
            error_class.value
            if isinstance(error_class, ErrorClass)
            else str(error_class)
        )
        age = now - float(target.get("created_ts") or now)
        delay = next_retry_delay(target["attempts"], error_class)
        if age > MAX_AGE_SECONDS:
            reason = "expired_24h"
            _move_to_dead_locked(root, bot_id, target, reason, now)
            return {"outcome": "dead", "entry": target, "reason": reason}
        if delay is None:
            if target["attempts"] >= MAX_ATTEMPTS:
                reason = "max_attempts"
            elif error_class in RETRYABLE_CLASSES:
                reason = "backoff_exhausted"
            elif error_class == ErrorClass.UNKNOWN:
                reason = "unknown_after_retry"
            else:
                reason = "permanent"
            _move_to_dead_locked(root, bot_id, target, reason, now)
            return {"outcome": "dead", "entry": target, "reason": reason}
        target["next_retry_ts"] = now + delay
        if not_before_ts is not None:
            target["next_retry_ts"] = max(target["next_retry_ts"], not_before_ts)
        _update_unlocked(root, bot_id, target)
        return {
            "outcome": "retry",
            "entry": dict(target),
            "reason": "scheduled",
            "delay": delay,
        }


def _move_to_dead_locked(root, bot_id, entry, reason, now):
    # Gọi bên trong _queue_lock: ghi dead rồi xóa khỏi queue.
    dead_row = {
        "delivery_id": entry.get("delivery_id"),
        "group_id": entry.get("group_id"),
        "bot_id": bot_id,
        "chat_id": entry.get("chat_id"),
        "kind": entry.get("kind"),
        "attempts": entry.get("attempts"),
        "created_ts": entry.get("created_ts"),
        "dead_reason": reason,
        "dead_ts": now,
        "dead_at": epoch_to_iso(now),
        "last_error_class": entry.get("last_error_class"),
    }
    append_jsonl(dead_path(root, bot_id), dead_row)
    _remove_unlocked(root, bot_id, entry.get("delivery_id"))


def mark_sent(root, bot_id, delivery_id, message_id=None, now=None):
    """Ghi nhận gửi thành công: send_log + xóa khỏi queue. Trả về
    entry đã xóa (hoặc None nếu không có trong queue)."""
    entry = get_entry(root, bot_id, delivery_id)
    append_send_log(
        root,
        bot_id,
        delivery_id,
        "sent",
        message_id=message_id,
        group_id=(entry or {}).get("group_id"),
        kind=(entry or {}).get("kind"),
    )
    if entry is not None:
        remove_entry(root, bot_id, delivery_id)
    return entry


def due_entries(root, bot_id, now=None):
    """Các entry tới hạn retry (next_retry_ts <= now), cũ nhất trước."""
    now = now_epoch() if now is None else now
    entries = [e for e in load_queue(root, bot_id) if float(e.get("next_retry_ts") or 0) <= now]
    entries.sort(key=lambda e: float(e.get("created_ts") or 0))
    return entries


# --- Chặn lane theo chat (Telegram 403 khi gửi — 03 §5) ---

def blocked_chats_path(root, bot_id):
    """File ghi các chat đang bị chặn gửi (bot bị chặn/kick khỏi
    chat đó). Lane chỉ mở lại khi có tin mới từ chat đó (dispatcher
    gọi :func:`unblock_chat`)."""
    return delivery_dir(root, bot_id) / "blocked_chats.json"


def load_blocked_chats(root, bot_id):
    """Đọc dict {chat_id: {blocked_at, reason}}; file hỏng/vắng -> {}."""
    data = read_json(blocked_chats_path(root, bot_id))
    if not isinstance(data, dict):
        return {}
    chats = data.get("chats")
    return chats if isinstance(chats, dict) else {}


def _save_blocked_chats(root, bot_id, chats):
    atomic_write_json(
        blocked_chats_path(root, bot_id), {"chats": chats}
    )


def is_chat_blocked(root, bot_id, chat_id):
    """True nếu chat đang bị chặn gửi."""
    return str(chat_id) in load_blocked_chats(root, bot_id)


def block_chat(root, bot_id, chat_id, reason=None, now=None):
    """Chặn gửi tới 1 chat (ghi bền). Trả về True nếu vừa chặn mới."""
    chats = load_blocked_chats(root, bot_id)
    key = str(chat_id)
    is_new = key not in chats
    chats[key] = {
        "blocked_at": epoch_to_iso(now_epoch() if now is None else now),
        "reason": reason or "send_403",
    }
    _save_blocked_chats(root, bot_id, chats)
    return is_new


def unblock_chat(root, bot_id, chat_id):
    """Mở lại 1 chat (có tin mới từ chat đó). Trả về True nếu chat
    đó đang bị chặn và vừa được mở."""
    chats = load_blocked_chats(root, bot_id)
    key = str(chat_id)
    if key not in chats:
        return False
    del chats[key]
    _save_blocked_chats(root, bot_id, chats)
    return True


# --- Khóa chống trùng khi gửi (O_EXCL theo delivery_id) ---

def _send_lock_path(root, bot_id, delivery_id):
    directory = ensure_dir(delivery_dir(root, bot_id) / "send_locks")
    return directory / ("%s.lock" % ids.sanitize_filename(str(delivery_id)))


def acquire_send_lock(root, bot_id, delivery_id, now=None, holder=""):
    """Giữ khóa gửi nguyên tử cho 1 delivery_id. True = giữ được,
    False = đang có người khác giữ (còn hạn). Khóa quá hạn lease thì
    được tiếp quản. Caller PHẢI gọi release_send_lock sau khi xong."""
    now = now_epoch() if now is None else now
    path = _send_lock_path(root, bot_id, delivery_id)
    payload = json.dumps(
        {"delivery_id": delivery_id, "holder": holder, "at": now}
    ).encode("utf-8")
    for _attempt in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            try:
                age = now - os.path.getmtime(path)
            except OSError:
                age = 0
            if age > SEND_LOCK_LEASE_SECONDS:
                try:
                    os.unlink(path)
                except OSError:
                    pass
                continue
            return False
        try:
            os.write(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
        return True
    return False


def release_send_lock(root, bot_id, delivery_id):
    """Bỏ khóa gửi. Trả về True nếu đã có khóa."""
    path = _send_lock_path(root, bot_id, delivery_id)
    existed = path.exists()
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError:
        pass
    return existed


@contextlib.contextmanager
def send_lock(root, bot_id, delivery_id, now=None, holder=""):
    """Context manager: giữ khóa gửi; raise RuntimeError nếu không
    giữ được. Luôn bỏ khóa khi thoát."""
    if not acquire_send_lock(root, bot_id, delivery_id, now=now, holder=holder):
        raise RuntimeError("delivery đang được gửi bởi tiến trình khác")
    try:
        yield
    finally:
        release_send_lock(root, bot_id, delivery_id)


def read_dead(root, bot_id):
    """Đọc dead.jsonl của bot."""
    from muse_common import read_jsonl

    entries, _skipped = read_jsonl(dead_path(root, bot_id))
    return [e for e in entries if isinstance(e, dict)]


def read_send_log(root, bot_id):
    """Đọc send_log.jsonl của bot."""
    from muse_common import read_jsonl

    entries, _skipped = read_jsonl(send_log_path(root, bot_id))
    return [e for e in entries if isinstance(e, dict)]

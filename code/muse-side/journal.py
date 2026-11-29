"""Nhật ký hội thoại 2 chiều (journal) — ``01`` §6.

File: ``journals/<bot_id>/<chat_key>.jsonl``, append-only, TOÀN VĂN,
không bao giờ xóa. Journal là DỮ LIỆU (được toàn văn theo thiết kế),
khác với log vận hành (cấm nội dung tin — SPEC S6). Tin bị lược phải
gắn cờ ``truncated: true`` và nói rõ khi trả lời.

``chat_key`` là ``chat_id`` đã sanitize để thành tên file.
"""

from __future__ import annotations

from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
from muse_common import append_jsonl, ensure_dir, now_iso, read_jsonl
from shared import ids


def chat_key_of(chat_id):
    return ids.sanitize_filename(str(chat_id))


def journal_path(root, bot_id, chat_key):
    ids.validate_bot_id(bot_id)
    directory = ensure_dir(Path(root) / "journals" / bot_id)
    return directory / ("%s.jsonl" % chat_key_of(chat_key))


def append(root, bot_id, chat_key, entry):
    """Append 1 dòng journal. ``entry`` là dict; hàm thêm ``at`` nếu
    thiếu. Trả về dòng đã ghi."""
    if not isinstance(entry, dict):
        raise ValueError("journal entry phải là dict")
    row = dict(entry)
    row.setdefault("at", now_iso())
    append_jsonl(journal_path(root, bot_id, chat_key), row)
    return row


def append_incoming(root, bot_id, record):
    """Ghi 1 tin đến (chiều vào) từ bản ghi chuẩn v1, toàn văn."""
    record = record or {}
    chat_id = record.get("chat_id")
    return append(
        root,
        bot_id,
        chat_id,
        {
            "direction": "in",
            "event_key": ids.event_key(bot_id, record.get("event_id", "")),
            "sender_id": record.get("sender_id"),
            "sender_name": record.get("sender_name"),
            "text": record.get("text"),
            "caption": record.get("caption"),
            "message_id": record.get("message_id"),
            "received_at": record.get("received_at"),
        },
    )


def append_outgoing(root, bot_id, chat_id, text, delivery_id=None,
                    event_key=None, kind="text", truncated=False):
    """Ghi 1 tin đã gửi đi thật (chiều ra), toàn văn."""
    return append(
        root,
        bot_id,
        chat_id,
        {
            "direction": "out",
            "kind": kind,
            "text": text,
            "delivery_id": delivery_id,
            "in_reply_to_event_key": event_key,
            "truncated": bool(truncated),
        },
    )


def read_journal(root, bot_id, chat_key):
    """Đọc toàn bộ journal của 1 chat -> list các dòng."""
    ids.validate_bot_id(bot_id)
    path = Path(root) / "journals" / bot_id / ("%s.jsonl" % chat_key_of(chat_key))
    entries, _skipped = read_jsonl(path)
    return [e for e in entries if isinstance(e, dict)]


def migrate_chat(root, bot_id, old_chat_id, new_chat_id):
    """Chuyển khóa journal khi Telegram đổi chat_id (03 §5).

    Mọi dòng của journal cũ được ghi thêm (giữ nguyên thứ tự và
    ``at``) vào journal mới, rồi file cũ bị xóa — mục journal không
    bao giờ mất, chỉ đổi khóa. Journal mới đã có dòng thì dòng cũ
    được ghi nối sau (thứ tự thời gian đọc theo ``at`` từng dòng).
    Trả về số dòng đã chuyển (0 nếu không có gì để chuyển).
    """
    ids.validate_bot_id(bot_id)
    old_key = chat_key_of(old_chat_id)
    new_key = chat_key_of(new_chat_id)
    if old_key == new_key:
        return 0
    old_path = Path(root) / "journals" / bot_id / ("%s.jsonl" % old_key)
    if not old_path.is_file():
        return 0
    entries, _skipped = read_jsonl(old_path)
    moved = 0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        append(root, bot_id, new_chat_id, entry)
        moved += 1
    try:
        old_path.unlink()
    except OSError:
        pass
    return moved

"""Sổ vòng đời việc (ledger) phía Muse — ``01`` §4.

File: ``ledgers/<bot_id>.jsonl``, append-only. Mỗi dòng::

    {"event_key": "...", "stage": "...", "at": "ISO-8601", "detail": {...}}

``detail`` CẤM chứa nội dung tin nhắn — chỉ id, mã, cờ (ví dụ
``delivery_id``, ``merged``). Ai ghi chặng nào: dispatcher ghi
``received``/``ignored_*``/``paused_hold``/``blocked_no_allowlist``/
``parked``/``unknown``; claim/ack ghi ``claimed``/``done``; worker ghi
``receipt_sent``/``result_sent``/``delegated``.
"""

from __future__ import annotations

from pathlib import Path

import muse_common
from muse_common import append_jsonl, ensure_dir, now_iso, read_jsonl
from shared import ids

# Chặng cố định. Họ ignored_* là tiền tố: mọi stage bắt đầu bằng
# "ignored_" đều hợp lệ (ignored_chat, ignored_sender, ...).
# "migrated" (Telegram đổi chat_id, 03 §5) và "lane_reopened" (mở lại
# lane sau 403, 03 §5) là chặng thông tin, không phải chặng cuối:
# dispatcher kiểm tra riêng, không xử lý lại nhờ record_once.
# "lane_unparked" (G2, 21/11): lane vừa được gỡ park (tay, tự gỡ khi
# cạn, hoặc khi delegated đóng) — cũng là chặng thông tin, không phải
# chặng cuối: ghi xong, tin trong lane được xử lý lại như thường.
STAGES = (
    "received",
    "claimed",
    "receipt_sent",
    "result_sent",
    "done",
    "delegated",
    "unknown",
    "paused_hold",
    "blocked_no_allowlist",
    "parked",
    "migrated",
    "lane_reopened",
    "lane_unparked",
)

# Chặng cuối: dispatcher không xử lý lại các tin đã ở chặng này.
TERMINAL_STAGES = ("done", "parked", "blocked_no_allowlist")

# Chặng "đang giữ": dispatcher không xử lý lại cho tới khi có quyết mới.
HELD_STAGES = ("unknown", "delegated")


def _validate_stage(stage):
    if stage in STAGES or (
        isinstance(stage, str) and stage.startswith("ignored_")
    ):
        return stage
    raise ValueError("stage không hợp lệ: %r" % (stage,))


def ledger_path(root, bot_id):
    ids.validate_bot_id(bot_id)
    return ensure_dir(Path(root) / "ledgers") / ("%s.jsonl" % bot_id)


def record(root, bot_id, event_key, stage, detail=None, at=None):
    """Append 1 chặng vào sổ. Trả về dòng đã ghi (dict)."""
    _validate_stage(stage)
    if not isinstance(event_key, str) or not event_key:
        raise ValueError("event_key phải là chuỗi không rỗng")
    entry = {
        "event_key": event_key,
        "stage": stage,
        "at": now_iso() if at is None else at,
        "detail": detail if isinstance(detail, dict) else {},
    }
    append_jsonl(ledger_path(root, bot_id), entry)
    return entry


def record_once(root, bot_id, event_key, stage, detail=None, at=None):
    """Ghi chặng chỉ khi chặng mới nhất của việc khác chặng này.

    Chống spam sổ khi dispatcher chạy mỗi chu kỳ mà tin vẫn ở cùng
    trạng thái (ví dụ paused_hold lặp lại). Trả về True nếu đã ghi.
    """
    if latest_stage(root, bot_id, event_key) == stage:
        return False
    record(root, bot_id, event_key, stage, detail=detail, at=at)
    return True


def read_ledger(root, bot_id):
    """Đọc toàn bộ sổ của bot -> list các dòng theo thứ tự ghi."""
    ids.validate_bot_id(bot_id)
    path = Path(root) / "ledgers" / ("%s.jsonl" % bot_id)
    entries, _skipped = read_jsonl(path)
    return [e for e in entries if isinstance(e, dict)]


def entries_for(root, bot_id, event_key):
    """Các dòng sổ của 1 việc, theo thứ tự ghi."""
    return [e for e in read_ledger(root, bot_id) if e.get("event_key") == event_key]


def latest_stage(root, bot_id, event_key):
    """Chặng mới nhất của 1 việc, hoặc None nếu chưa có dòng nào."""
    entries = entries_for(root, bot_id, event_key)
    if not entries:
        return None
    return entries[-1].get("stage")


def is_terminal(root, bot_id, event_key):
    """True nếu việc đã ở chặng cuối (done/parked/blocked_no_allowlist)
    hoặc họ ignored_*."""
    stage = latest_stage(root, bot_id, event_key)
    if stage is None:
        return False
    return stage in TERMINAL_STAGES or stage.startswith("ignored_")


def is_held(root, bot_id, event_key):
    """True nếu việc đang bị giữ (unknown/delegated): không xử lý lại."""
    return latest_stage(root, bot_id, event_key) in HELD_STAGES

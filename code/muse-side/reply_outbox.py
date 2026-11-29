"""Outbox trả lời phía Muse — đường đồng bộ trả lời K2, GĐ3b
(``04`` §4, quyết UI4/Q1).

Sau mỗi lần gửi đạt kết quả CUỐI (đã gửi hoặc thư chết), Sender ghi
thêm 1 dòng vào ``delivery/<bot_id>/reply_outbox.jsonl`` (append-only,
600). Syncer (``sync_replies.py``) đẩy các dòng này về receiver trên
PC; UI hợp nhất tin đến + trả lời để hiện toàn văn 2 chiều.

Dòng outbox (đúng schema ``04`` §4, bản v0.4)::

    {reply_key, bot_id, chat_id, chat_title, in_reply_to_event_key,
     sent_at, status, message_id, kind, text_full, caption,
     error_class, retry_count, group_id?}

``group_id`` (chuỗi, nullable cho dòng cũ — v0.4, doc 09 §12 #16):
mọi phần của cùng 1 lần trả lời (mọi chunk của 1 lần gửi dài bị chia
nhỏ, hoặc các lệnh gửi cùng mang 1 ``group_id`` do bên gọi cấp) mang
CÙNG 1 ``group_id``; mỗi lần trả lời riêng có ``group_id`` riêng.
Sender lấy ``group_id`` từ entry delivery (tầng delivery đã có sẵn
``group_id`` — xem ``delivery.enqueue``) và ghi nguyên sang dòng
outbox. Dòng cũ thiếu trường này (hoặc ``group_id`` null) vẫn đọc
được; khi đếm theo nhóm thì mỗi dòng thiếu ``group_id`` được tính là
1 nhóm riêng (xem :func:`count_sent_groups` — quy ước này đội UI
gương lại khi đếm từ ``replies.jsonl`` phía PC).

``reply_key`` = ``delivery_id`` (duy nhất theo bot). Vì receiver dedupe
theo ``reply_key`` (dòng đầu tiên thắng), Sender CHỈ ghi dòng khi kết
quả đã cuối (``sent``/``dead``) — lần gửi thất bại nhưng còn lịch retry
thì KHÔNG ghi, nếu không dòng ``failed`` sẽ chặn dòng ``sent`` sau đó
của cùng 1 delivery. Trạng thái ``failed`` trong schema được receiver
và UI chấp nhận (tương thích tới), nhưng Sender vòng này không ghi
(diễn giải, ghi rõ trong ``WEB-UI.md``). Thiếu 1 dòng outbox thì lần
gửi đó vẫn thành công, chỉ là UI chưa thấy — phát hiện bằng đối chiếu
định kỳ (syncer log số dòng, UI đếm dòng ``replies.jsonl``).

Module này KHÔNG chứa nội dung bí mật nào ngoài toàn văn trả lời
(đã gửi đi thật); file outbox vẫn giữ quyền 600 như ``queue.json``.
"""

from __future__ import annotations

from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
from muse_common import (
    append_jsonl,
    ensure_dir,
)
from shared import ids

OUTBOX_FILENAME = "reply_outbox.jsonl"

# Trạng thái outbox theo 04 §4. Sender vòng này chỉ ghi "sent"/"dead"
# (xem docstring module); "failed" được chấp nhận khi đọc.
OUTBOX_STATUSES = ("sent", "failed", "dead")

_REQUIRED_FIELDS = (
    "reply_key",
    "bot_id",
    "chat_id",
    "sent_at",
    "status",
    "kind",
)


def outbox_path(root, bot_id):
    """Đường dẫn file outbox của 1 bot."""
    ids.validate_bot_id(bot_id)
    return ensure_dir(Path(root) / "delivery" / bot_id) / OUTBOX_FILENAME


def validate_outbox_row(row):
    """Kiểm tra 1 dòng outbox; trả về danh sách lỗi (rỗng = hợp lệ)."""
    errors = []
    if not isinstance(row, dict):
        return ["dòng outbox phải là dict"]
    for field in _REQUIRED_FIELDS:
        value = row.get(field)
        if not isinstance(value, str) or not value:
            errors.append("%s phải là chuỗi không rỗng" % field)
    if row.get("status") not in OUTBOX_STATUSES:
        errors.append("status phải là một trong %s" % (OUTBOX_STATUSES,))
    for field in ("text_full", "caption", "message_id", "error_class",
                  "chat_title", "in_reply_to_event_key", "group_id",
                  "retry_of"):
        value = row.get(field)
        if value is not None and not isinstance(value, str):
            errors.append("%s phải là chuỗi hoặc null" % field)
    retry_count = row.get("retry_count")
    if retry_count is not None and (
        not isinstance(retry_count, int) or isinstance(retry_count, bool)
        or retry_count < 0
    ):
        errors.append("retry_count phải là số nguyên >= 0 hoặc null")
    return errors


def append_outbox(root, bot_id, row):
    """Ghi thêm 1 dòng vào outbox (append + fsync, 600).

    Raise ``ValueError`` nếu dòng không hợp lệ. Caller (Sender) PHẢI
    bắt lỗi này: ghi outbox thất bại không được làm hỏng lần gửi.
    """
    errors = validate_outbox_row(row)
    if errors:
        raise ValueError("dòng outbox không hợp lệ: %s" % "; ".join(errors))
    ids.validate_bot_id(bot_id)
    if row.get("bot_id") != bot_id:
        raise ValueError("bot_id trong dòng outbox không khớp thư mục bot")
    append_jsonl(outbox_path(root, bot_id), row, mode=0o600)
    return row


def read_outbox(root, bot_id):
    """Đọc outbox: trả về (rows, total_lines, skipped).

    ``rows`` là list ``(line_no, row)`` với ``line_no`` đếm từ 1 theo
    DÒNG VẬT LÝ trong file (kể cả dòng hỏng) — syncer dùng số dòng này
    làm cursor nên phải ổn định. Dòng hỏng/không phải dict bị bỏ qua
    (đếm vào ``skipped``); dòng trống không tính.
    """
    ids.validate_bot_id(bot_id)
    path = Path(root) / "delivery" / bot_id / OUTBOX_FILENAME
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return [], 0, 0
    rows = []
    skipped = 0
    lines = text.splitlines()
    total = len(lines)
    for line_no, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            import json

            row = json.loads(line)
        except ValueError:
            skipped += 1
            continue
        if not isinstance(row, dict):
            skipped += 1
            continue
        rows.append((line_no, row))
    return rows, total, skipped


def count_outbox(root, bot_id):
    """Tổng số dòng vật lý trong outbox (kể cả dòng hỏng)."""
    _rows, total, _skipped = read_outbox(root, bot_id)
    return total


def read_outbox_rows(root, bot_id):
    """Đọc nhanh chỉ các dòng hợp lệ (không kèm số dòng)."""
    rows, _total, _skipped = read_outbox(root, bot_id)
    return [row for _line_no, row in rows]


def sent_group_key(row, fallback=None):
    """Khóa nhóm của 1 dòng trả lời đã gửi (quy ước đếm nhóm v0.4).

    Chỉ dùng cho dòng ``status == "sent"`` — dòng khác trả về None.
    Dòng có ``group_id`` là chuỗi không rỗng thì khóa là
    ``("group", group_id)``; dòng thiếu ``group_id`` (dòng cũ, null,
    rỗng, hoặc không phải chuỗi) thì mỗi dòng là 1 nhóm riêng, khóa
    là ``("single", reply_key)`` (``reply_key`` thiếu thì dùng
    ``fallback`` do bên gọi cấp, vd: vị trí dòng).

    Đây là bản tham chiếu của quy ước đếm nhóm cho bước 7 luồng
    chuyển (doc 09 §4.3 kiểm tra (3), C1): đội UI KHÔNG import
    module này (code phía PC triển khai riêng) mà gương đúng quy
    ước này khi đếm từ ``replies.jsonl``.
    """
    if not isinstance(row, dict) or row.get("status") != "sent":
        return None
    group_id = row.get("group_id")
    if isinstance(group_id, str) and group_id:
        return ("group", group_id)
    reply_key = row.get("reply_key")
    if isinstance(reply_key, str) and reply_key:
        return ("single", reply_key)
    return ("single", fallback)


def count_sent_groups(rows):
    """Đếm số nhóm trả lời trong các dòng đã cho (quy ước v0.4).

    Chỉ đếm dòng ``status == "sent"``; các dòng cùng ``group_id``
    tính là 1 nhóm; mỗi dòng thiếu ``group_id`` tính là 1 nhóm
    riêng (xem :func:`sent_group_key`). Bên gọi tự lọc trước các
    dòng cần đếm (vd: UI chỉ đếm các trả lời ghép cặp với 1 tin
    test trong cửa sổ ghép cặp) — hàm này chỉ đếm nhóm trong đúng
    danh sách được đưa vào.
    """
    keys = set()
    for index, row in enumerate(rows):
        key = sent_group_key(row, fallback=index)
        if key is not None:
            keys.add(key)
    return len(keys)

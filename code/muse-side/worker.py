"""Khung worker phía Muse — SPEC F9–F11, ``01`` §4/§9.

KHUNG, KHÔNG PHẢI AI SUY NGHĨ: khung lo việc nạp đúng bối cảnh, gọi
hàm ``respond`` được tiêm vào để tạo nội dung trả lời (mô phỏng: hàm
giả; thật: agent Muse), gửi qua Sender, ghi sổ/journal/memo, ack.

LUẬT 600s + CẤM /tmp (F10): lượt của hook worker bị giới hạn cứng
600 giây; khung KHÔNG THỂ cưỡng chế thời gian của agent — giới hạn
này được ghi rõ ở đây để caller (agent thật) tự tuân thủ: việc ước
lượng >~5 phút thì giao xưởng (delegated), không làm inline; file
tạm KHÔNG được ghi vào /tmp (mất khi thay máy) mà phải ghi vào
workspace bền. Khung chỉ cưỡng chế được phần nó kiểm soát: giao
xưởng thì không ack, không gửi.

Cô lập (F9): 1 lượt = 1 bot; chỉ nạp prompt lõi + thẻ riêng của đúng
bot + trí nhớ đúng namespace bot — qua các hàm nạp được tiêm vào để
test khẳng định được tính cô lập.

D1 (01 §9): tin tồn >30 phút -> gộp thành 1 lượt thức duy nhất, 1 tin
trả lời gộp mở đầu bằng câu thừa nhận chậm trễ (tham số
``delay_ack_text``; mặc định là chuỗi PLACEHOLDER rõ ràng
``__DELAY_ACK_CHUA_DUYET__`` — CẤM tự bịa câu chữ cuối cùng, Q2 chờ
chủ nhân duyệt). Nội dung không còn phù hợp PHẢI được nêu tên trong
tin gộp: khung BẮT BUỘC hàm respond trả về cả danh sách
``skipped_named`` — thiếu thì từ chối gửi gộp (raise WorkerRefused).
Mỗi file trong nhóm gộp ghi ledger ``result_sent`` cùng 1
``delivery_id`` + ``merged: true``.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
import claims
import journal
import ledger
import memory_store
from muse_common import (
    atomic_write_json,
    ensure_dir,
    iso_to_epoch,
    now_epoch,
    now_iso,
)
from shared import ids

# PLACEHOLDER rõ ràng — câu chữ cuối cùng do chủ nhân duyệt (Q2).
# CẤM dùng chuỗi này làm câu trả lời thật cho người dùng.
DELAY_ACK_PLACEHOLDER = "__DELAY_ACK_CHUA_DUYET__"

STALE_AGE_SECONDS = 30 * 60  # D1: tin tồn >30 phút
DELEGATED_DIRNAME = "delegated"
HANDOFF_RESULTS_DIRNAME = "handoff_results"


class WorkerRefused(Exception):
    """Khung từ chối gửi (vd: thiếu skipped_named khi gộp D1)."""


class WorkerError(Exception):
    """Lỗi khung worker (cô lập, dữ liệu)."""


def _item_record(item):
    if isinstance(item, dict):
        record = item.get("record")
        if isinstance(record, dict):
            return record
        return item
    return {}


def _item_event_key(bot_id, item):
    if isinstance(item, dict) and item.get("event_key"):
        return item["event_key"]
    record = _item_record(item)
    event_id = item.get("event_id") or record.get("event_id") or ""
    return ids.event_key(bot_id, str(event_id))


def _item_age_seconds(item, now):
    record = _item_record(item)
    received_at = item.get("received_at") or record.get("received_at")
    epoch = iso_to_epoch(received_at) if received_at else None
    if epoch is None:
        return 0
    return max(0.0, now - epoch)


def run_wake(bot_id, lane_items, ctx):
    """Chạy 1 lượt thức cho 1 lane của 1 bot.

    ``lane_items``: list các file queue đã đọc (dict, mỗi dict có
    ``record`` + ``seq`` + ``event_id``), đã sắp xếp theo seq.
    ``ctx``: dict các hàm/dữ liệu tiêm vào::

        root (bắt buộc), sender (bắt buộc để gửi),
        load_prompts(bot_id) -> (core_text, card_text),
        load_memory(bot_id, query) -> [context_strings],
        respond(context) -> Reply dict,
        now (epoch, mặc định: bây giờ),
        merged (bool, mặc định: tự phát hiện theo tuổi tin),
        delay_ack_text (mặc định: PLACEHOLDER),
        send_receipt (bool), receipt_hook(bot_id, chat_id),
        delegate_brief / delegate_deadline (ép giao xưởng),
        holder (chuỗi định danh người giữ claim).

    Reply dict từ ``respond``::

        {"text": "...", "kind": "text",
         "skipped_named": [...],        # BẮT BUỘC khi gộp D1
         "delegate": bool, "brief": "...", "deadline": ...,
         "memo": {"text": "...", "tier": "A|B", "from_owner": bool},
         "est_tokens": int}

    Trả về dict kết quả. Raise WorkerRefused khi từ chối gửi gộp.
    """
    ids.validate_bot_id(bot_id)
    if not lane_items:
        raise WorkerError("lane_items rỗng")
    root = Path(ctx["root"])
    sender = ctx.get("sender")
    now = ctx.get("now", now_epoch())
    delay_ack_text = ctx.get("delay_ack_text", DELAY_ACK_PLACEHOLDER)

    # Cô lập: mọi item phải thuộc đúng bot này.
    records = []
    for item in lane_items:
        record = _item_record(item)
        item_bot = item.get("bot_id") or record.get("bot_id")
        if item_bot is not None and item_bot != bot_id:
            raise WorkerError("lane_items lẫn bot khác: %s" % item_bot)
        records.append(record)
    chat_id = str(records[0].get("chat_id"))
    event_keys = [_item_event_key(bot_id, item) for item in lane_items]

    # Nạp bối cảnh — CHỈ đúng bot này (loader ghi lại để test khẳng định).
    load_prompts = ctx.get("load_prompts") or (lambda _b: ("", ""))
    core_text, card_text = load_prompts(bot_id)
    load_memory = ctx.get("load_memory") or (lambda _b, _q: [])
    query_text = records[-1].get("text") or records[-1].get("caption") or ""
    memory_context = load_memory(bot_id, query_text)

    # Phát hiện gộp D1: cờ merged từ dispatcher, hoặc bất kỳ tin nào
    # trong lane tồn >30 phút.
    merged = bool(ctx.get("merged", False))
    if not merged:
        merged = any(
            _item_age_seconds(item, now) > STALE_AGE_SECONDS
            for item in lane_items
        )

    # Receipt nếu việc dài (caller ước lượng >1 phút): qua hook tiêm
    # vào (test quan sát được) hoặc qua Sender (typing).
    if ctx.get("send_receipt"):
        receipt_hook = ctx.get("receipt_hook")
        if receipt_hook is not None:
            receipt_hook(bot_id, chat_id)
        elif sender is not None:
            sender.send_typing(bot_id, chat_id)
        for event_key in event_keys:
            ledger.record(
                root, bot_id, event_key, "receipt_sent",
                detail={"via": "receipt_hook" if receipt_hook else "typing"},
            )

    respond = ctx.get("respond")
    if respond is None:
        raise WorkerError("ctx thiếu hàm respond")
    context = {
        "bot_id": bot_id,
        "chat_id": chat_id,
        "records": records,
        "lane_items": lane_items,
        "event_keys": event_keys,
        "core_text": core_text,
        "card_text": card_text,
        "memory_context": memory_context,
        "merged": merged,
        "delay_ack_text": delay_ack_text,
        "now": now,
    }
    reply = respond(context) or {}
    if not isinstance(reply, dict):
        raise WorkerError("respond phải trả về dict")

    # Việc nặng -> giao xưởng, KHÔNG ack.
    if reply.get("delegate") or ctx.get("delegate_brief") is not None:
        brief = reply.get("brief") or ctx.get("delegate_brief") or ""
        task_id = uuid.uuid4().hex
        result_path = str(
            root / HANDOFF_RESULTS_DIRNAME / ("%s.json" % task_id)
        )
        profile = {
            "task_id": task_id,
            "bot_id": bot_id,
            "chat_id": chat_id,
            "event_key": event_keys[0],
            "event_keys": event_keys,
            "brief": brief,
            "deadline": reply.get("deadline") or ctx.get("delegate_deadline"),
            "result_path": result_path,
            "created_at": now_iso(),
            "merged": merged,
        }
        ensure_dir(root / DELEGATED_DIRNAME)
        atomic_write_json(
            root / DELEGATED_DIRNAME / ("%s.json" % task_id), profile
        )
        for event_key in event_keys:
            ledger.record(
                root, bot_id, event_key, "delegated",
                detail={"task_id": task_id},
            )
            # Không ack (không ghi done) nhưng bỏ giữ claim để
            # dispatcher không đánh dấu unknown khi lease hết hạn:
            # việc delegated được theo dõi qua hồ sơ, không qua claim.
            claims.release(root, event_key)
        return {"status": "delegated", "task_id": task_id,
                "event_keys": event_keys}

    text = reply.get("text")
    if text is None or (isinstance(text, str) and text == ""):
        # Không có gì để trả lời: ack + done (không gửi tin rỗng).
        for event_key in event_keys:
            claims.ack(root, event_key)
            ledger.record(
                root, bot_id, event_key, "done",
                detail={"no_reply": True, "merged": merged},
            )
        return {"status": "no_reply", "event_keys": event_keys}

    # Gộp D1: BẮT BUỘC skipped_named; thiếu thì từ chối gửi gộp.
    # (Danh sách chỉ để kiểm tra hợp đồng — tên phải nằm trong text
    # trả lời do respond soạn, không ghi vào ledger.)
    if merged and "skipped_named" not in reply:
        raise WorkerRefused(
            "gop D1 thieu skipped_named: noi dung khong con phu hop "
            "phai duoc neu ten trong tin gop"
        )
    if merged and not text.startswith(delay_ack_text):
        text = delay_ack_text + "\n\n" + text

    if sender is None:
        raise WorkerError("ctx thiếu sender")
    outcome = sender.send(
        {
            "bot_id": bot_id,
            "chat_id": chat_id,
            "kind": reply.get("kind", "text"),
            "text": text,
            "caption": reply.get("caption"),
            "local_path": reply.get("local_path"),
            "file_url": reply.get("file_url"),
            "reply_to_message_id": reply.get("reply_to_message_id"),
            "thread_id": reply.get("thread_id"),
            "event_key": event_keys[0],
        }
    )
    delivery_ids = outcome.get("delivery_ids") or []
    primary_delivery_id = delivery_ids[0] if delivery_ids else None
    if outcome.get("status") in ("sent", "partial", "dead", "retry", "backoff"):
        # Gửi đã vào sổ delivery (kể cả đang retry): ghi result_sent
        # cho mọi file trong nhóm, cùng 1 delivery_id + merged (01 §9).
        # KHÔNG ghi skipped_named vào ledger: tên nội dung bỏ qua phải
        # nằm TRONG tin trả lời gộp (việc của respond), còn ledger
        # detail cấm nội dung tin (chỉ id/mã/cờ) — sửa vòng 3.
        for event_key in event_keys:
            ledger.record(
                root, bot_id, event_key, "result_sent",
                detail={
                    "delivery_id": primary_delivery_id,
                    "group_id": outcome.get("group_id"),
                    "merged": merged,
                    "send_status": outcome.get("status"),
                },
            )
    if outcome.get("status") not in ("sent", "partial"):
        # Chưa gửi xong (retry/backoff/dead): KHÔNG ack — dispatcher
        # theo dõi qua delivery queue / retry-runner; claim giữ lại
        # tới khi lease hết hạn rồi re-wake xử lý tiếp.
        return {
            "status": "send_pending",
            "outcome": outcome,
            "event_keys": event_keys,
        }

    # Journal 2 chiều + memo (đúng namespace bot, đúng Tier).
    for item, record in zip(lane_items, records):
        journal.append_incoming(root, bot_id, record)
    journal.append_outgoing(
        root, bot_id, chat_id, text,
        delivery_id=primary_delivery_id, event_key=event_keys[0],
    )
    memo = reply.get("memo")
    memo_result = None
    if isinstance(memo, dict) and memo.get("text"):
        memo_result = memory_store.write_memo(
            root, bot_id, chat_id, memo["text"], memo.get("tier", "B"),
            from_owner=bool(memo.get("from_owner", False)),
            from_stranger=bool(memo.get("from_stranger", False)),
            forwarded_command=bool(memo.get("forwarded_command", False)),
            source="worker",
        )

    for event_key in event_keys:
        claims.ack(root, event_key)
        ledger.record(
            root, bot_id, event_key, "done",
            detail={"merged": merged, "delivery_id": primary_delivery_id},
        )
    return {
        "status": "replied",
        "event_keys": event_keys,
        "delivery_ids": delivery_ids,
        "group_id": outcome.get("group_id"),
        "message_ids": outcome.get("message_ids"),
        "merged": merged,
        "memo": memo_result,
        "est_tokens": reply.get("est_tokens"),
    }

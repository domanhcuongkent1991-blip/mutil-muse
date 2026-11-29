"""Xu ly yeu cau gui lai thu chet (NS-02, T3m — quyet D11 (b)).

UI ghi yeu cau vao ``data/<bot_id>/retry_dead_requests.jsonl`` phia
PC; gateway phuc vu qua ``GET /v1/bots/<bot_id>/retry-dead``;
fetcher keo moi chu ky va goi :func:`process_requests` o day.

Luat:
- Moi yeu cau chi xu ly 1 lan: ``request_id`` da co trong
  ``retry_dead/<bot_id>/processed.json`` thi bo qua (chong keo
  lap lai khi cursor phia Muse bi dat lai).
- Thu goc phai con ``dead`` trong outbox; neu da co lan thu
  thanh cong (dong co ``retry_of`` tro ve ``reply_key`` goc,
  status ``sent``) thi tra ``already_sent``, khong tao
  ``reply_key`` moi, khong gui trung.
- Lan thu moi dung ``reply_key`` moi do UI sinh (nam trong yeu
  cau), ghi ``retry_of`` tro ve ``reply_key`` goc, gui qua dung
  Sender nhu tin thuong (``delivery.enqueue``) — du so lan thu
  lai tu dong nhu tin thuong, khong vo han.
- Yeu cau xau (thieu truong) hoac thu goc khong con trong outbox
  van ghi ``processed`` de khoi keo lap; KHONG tu dong thu lai
  thu chet khi khong ai bam.
"""

from pathlib import Path

import muse_common  # noqa: F401  (dua repo root len sys.path)
import delivery
from muse_common import atomic_write_json, read_json
from reply_outbox import read_outbox_rows

RESULT_QUEUED = "queued"
RESULT_ALREADY_SENT = "already_sent"
RESULT_NOT_FOUND = "not_found"
RESULT_INVALID = "invalid"


def _processed_path(root, bot_id):
    return Path(root) / "retry_dead" / bot_id / "processed.json"


def load_processed(root, bot_id):
    """Doc bang request_id da xu ly ({request_id: {...}})."""
    data = read_json(_processed_path(root, bot_id))
    return data if isinstance(data, dict) else {}


def _save_processed(root, bot_id, processed):
    atomic_write_json(_processed_path(root, bot_id), processed)


def process_requests(root, bot_id, requests, log_fn=None):
    """Xu ly 1 dot yeu cau gui lai thu chet.

    Tra ve danh sach ket qua ``[{request_id, result,
    new_reply_key}]`` — ``result`` trong (``queued``,
    ``already_sent``, ``not_found``, ``invalid``). Chi
    ``queued`` moi tao entry gui moi; ``already_sent`` tra ve
    ``reply_key`` cua lan thu da thanh cong.
    """
    if log_fn is None:
        def log_fn(_message):
            return None
    if not isinstance(requests, list):
        return []
    processed = load_processed(root, bot_id)
    rows = read_outbox_rows(root, bot_id)
    by_key = {}
    sent_retry_of = {}
    for row in rows:
        key = row.get("reply_key")
        if isinstance(key, str) and key and key not in by_key:
            by_key[key] = row
        retry_of = row.get("retry_of")
        if (isinstance(retry_of, str) and retry_of
                and row.get("status") == "sent"):
            sent_retry_of[retry_of] = key
    results = []
    changed = False
    for request in requests:
        if not isinstance(request, dict):
            continue
        request_id = request.get("request_id")
        reply_key = request.get("reply_key")
        new_reply_key = request.get("new_reply_key")
        if not isinstance(request_id, str) or not request_id:
            continue
        if request_id in processed:
            continue
        if (not isinstance(reply_key, str) or not reply_key
                or not isinstance(new_reply_key, str)
                or not new_reply_key):
            processed[request_id] = {"result": RESULT_INVALID,
                                     "new_reply_key": None}
            changed = True
            results.append({"request_id": request_id,
                            "result": RESULT_INVALID,
                            "new_reply_key": None})
            log_fn("retry_dead bot=%s: yeu cau %s thieu truong, bo qua"
                   % (bot_id, request_id))
            continue
        original = by_key.get(reply_key)
        if original is None or original.get("status") != "dead":
            processed[request_id] = {"result": RESULT_NOT_FOUND,
                                     "new_reply_key": None}
            changed = True
            results.append({"request_id": request_id,
                            "result": RESULT_NOT_FOUND,
                            "new_reply_key": None})
            log_fn("retry_dead bot=%s: thu goc %s khong con dead, bo qua"
                   % (bot_id, reply_key))
            continue
        sent_key = sent_retry_of.get(reply_key)
        if sent_key:
            processed[request_id] = {"result": RESULT_ALREADY_SENT,
                                     "new_reply_key": sent_key}
            changed = True
            results.append({"request_id": request_id,
                            "result": RESULT_ALREADY_SENT,
                            "new_reply_key": sent_key})
            log_fn("retry_dead bot=%s: thu %s da gui roi (%s), "
                   "khong gui trung" % (bot_id, reply_key, sent_key))
            continue
        # Chong gui trung khi processed.json bi mat sau khi entry da
        # xep: entry co delivery_id = new_reply_key thi coi nhu da
        # xep, khong enqueue them.
        if delivery.get_entry(root, bot_id, new_reply_key) is not None:
            processed[request_id] = {"result": RESULT_QUEUED,
                                     "new_reply_key": new_reply_key}
            changed = True
            results.append({"request_id": request_id,
                            "result": RESULT_QUEUED,
                            "new_reply_key": new_reply_key})
            log_fn("retry_dead bot=%s: %s da co trong hang gui, "
                   "khong xep them" % (bot_id, new_reply_key))
            continue
        try:
            delivery.enqueue(
                root, bot_id, original.get("chat_id") or "",
                original.get("kind") or "text",
                text=original.get("text_full"),
                caption=original.get("caption"),
                delivery_id=new_reply_key,
                event_key=original.get("in_reply_to_event_key"),
                retry_of=reply_key,
            )
        except (OSError, ValueError) as exc:
            log_fn("retry_dead bot=%s: ghi delivery loi class=%s"
                   % (bot_id, type(exc).__name__))
            continue
        processed[request_id] = {"result": RESULT_QUEUED,
                                 "new_reply_key": new_reply_key}
        changed = True
        results.append({"request_id": request_id,
                        "result": RESULT_QUEUED,
                        "new_reply_key": new_reply_key})
        log_fn("retry_dead bot=%s: da xep gui lai %s -> %s"
               % (bot_id, reply_key, new_reply_key))
    if changed:
        try:
            _save_processed(root, bot_id, processed)
        except OSError as exc:
            log_fn("retry_dead bot=%s: ghi processed loi class=%s"
                   % (bot_id, type(exc).__name__))
    return results

"""Sổ vòng đời việc trung tâm phía Muse — doc 10 §6.5 (mirror ledger bot).

File: ``center_ledger.jsonl`` (mỗi tài khoản, trong workspace của
mình), append-only. Mỗi dòng::

    {"account_id": "...", "task_id": "...", "stage": "...",
     "at": "ISO-8601", "detail": {...}}

Chuỗi: ``received -> accepted -> working -> reported -> confirmed``;
nhánh ``cancelled`` (việc bị hủy khi đang làm); ``unknown`` (kẹt giữa
chừng sau thay máy ảo — boot-scan: claim dở + heartbeat cũ hơn 15
phút -> ``unknown``, không chạy lại mù).

Ai ghi chặng nào: center_dispatcher ghi ``received``; worker ghi
``accepted``/``working``/``reported``; hub (qua feed) là nguồn cho
``confirmed``/``cancelled`` (phía Muse không tự ghi ``confirmed`` —
chỉ hub mới biết người giao đã xác nhận; dispatcher chỉ ghi lại
trạng thái hub đã báo qua feed).

``detail`` CẤM chứa nội dung việc/tin — chỉ id, mã, cờ.

Đối chiếu định kỳ (như đối chiếu outbox<->replies): mỗi giờ, đếm
việc local so với việc trên hub (caller cung cấp ảnh hub qua
``hub_tasks``); lệch -> log + báo, không tự sửa lặng lẽ.
"""

from __future__ import annotations

from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
from muse_common import (
    append_jsonl,
    atomic_write_json,
    ensure_dir,
    now_epoch,
    now_iso,
    read_json,
    read_jsonl,
)
from shared import ids

STAGES = (
    "received",
    "accepted",
    "working",
    "reported",
    "confirmed",
    "cancelled",
    "unknown",
)

# Chặng cuối: dispatcher không xử lý lại các việc đã ở chặng này.
TERMINAL_STAGES = ("confirmed", "cancelled")

# Chặng "đang giữ": dispatcher không xử lý lại cho tới khi có quyết mới.
HELD_STAGES = ("unknown",)

RECONCILE_INTERVAL_SECONDS = 3600  # đối chiếu tối đa 1 lần/giờ


def _validate_stage(stage):
    if stage in STAGES:
        return stage
    raise ValueError("stage không hợp lệ: %r" % (stage,))


def ledger_path(root):
    return ensure_dir(Path(root)) / "center_ledger.jsonl"


def record(root, account_id, task_id, stage, detail=None, at=None):
    """Append 1 chặng vào sổ. Trả về dòng đã ghi (dict)."""
    _validate_stage(stage)
    ids.validate_bot_id(account_id)  # account_id cùng mẫu bot_id
    if not isinstance(task_id, str) or not task_id:
        raise ValueError("task_id phải là chuỗi không rỗng")
    entry = {
        "account_id": account_id,
        "task_id": task_id,
        "stage": stage,
        "at": now_iso() if at is None else at,
        "detail": detail if isinstance(detail, dict) else {},
    }
    append_jsonl(ledger_path(root), entry)
    return entry


def record_once(root, account_id, task_id, stage, detail=None, at=None):
    """Ghi chặng chỉ khi chặng mới nhất của việc khác chặng này.

    Chống spam sổ khi dispatcher chạy mỗi chu kỳ mà việc vẫn ở cùng
    trạng thái. Trả về True nếu đã ghi.
    """
    if latest_stage(root, account_id, task_id) == stage:
        return False
    record(root, account_id, task_id, stage, detail=detail, at=at)
    return True


def read_ledger(root, account_id=None):
    """Đọc toàn bộ sổ -> list các dòng theo thứ tự ghi. ``account_id``
    None = đọc mọi tài khoản (sổ là file chung 1 tài khoản/VM nên
    thường chỉ có 1 account_id)."""
    entries, _skipped = read_jsonl(ledger_path(root))
    rows = [e for e in entries if isinstance(e, dict)]
    if account_id is not None:
        rows = [e for e in rows if e.get("account_id") == account_id]
    return rows


def entries_for(root, account_id, task_id):
    """Các dòng sổ của 1 việc, theo thứ tự ghi."""
    return [
        e for e in read_ledger(root, account_id)
        if e.get("task_id") == task_id
    ]


def latest_stage(root, account_id, task_id):
    """Chặng mới nhất của 1 việc, hoặc None nếu chưa có dòng nào."""
    entries = entries_for(root, account_id, task_id)
    if not entries:
        return None
    return entries[-1].get("stage")


def is_terminal(root, account_id, task_id):
    """True nếu việc đã ở chặng cuối (confirmed/cancelled)."""
    return latest_stage(root, account_id, task_id) in TERMINAL_STAGES


def is_held(root, account_id, task_id):
    """True nếu việc đang bị giữ (unknown): không xử lý lại."""
    return latest_stage(root, account_id, task_id) in HELD_STAGES


def _reconcile_state_path(root):
    return Path(root) / "center" / "reconcile_state.json"


def reconcile(root, account_id, hub_tasks, now=None, log_fn=None,
              alert_fn=None, force=False):
    """Đối chiếu việc local với hub (mỗi giờ 1 lần, trừ khi force).

    ``hub_tasks``: dict {task_id: status} lấy từ hub (caller tự kéo
    qua feed — hàm này không gọi mạng, để test được). So với bản
    local trong ``center_tasks/``: việc hub có mà local thiếu, việc
    local có mà hub không có, trạng thái lệch. Lệch -> log + báo,
    KHÔNG tự sửa. Trả về dict thống kê (chỉ số đếm + danh sách
    task_id lệch, không nội dung).
    """
    log_fn = log_fn or (lambda msg: print(msg, flush=True))
    alert_fn = alert_fn or (
        lambda kind, acc, detail: print(
            "ALERT kind=%s account=%s detail=%s" % (kind, acc, detail),
            flush=True))
    now = now_epoch() if now is None else now
    state_path = _reconcile_state_path(root)
    state = read_json(state_path)
    if not isinstance(state, dict):
        state = {}
    entry = state.get(account_id) if isinstance(state.get(account_id), dict) else {}
    last_run = entry.get("last_run")
    if (not force and isinstance(last_run, (int, float))
            and (now - last_run) < RECONCILE_INTERVAL_SECONDS):
        return {"skipped": True, "checked": 0, "missing_local": [],
                "missing_hub": [], "status_mismatch": []}
    local = {}
    tasks_dir = Path(root) / "center_tasks"
    if tasks_dir.is_dir():
        for path in sorted(tasks_dir.glob("*.json")):
            data = read_json(path)
            if not isinstance(data, dict):
                continue
            record = data.get("record")
            if not isinstance(record, dict):
                continue
            task_id = record.get("task_id") or data.get("task_id")
            if isinstance(task_id, str) and task_id:
                local[task_id] = record.get("status")
    hub_tasks = hub_tasks if isinstance(hub_tasks, dict) else {}
    missing_local = sorted(set(hub_tasks) - set(local))
    missing_hub = sorted(set(local) - set(hub_tasks))
    status_mismatch = sorted(
        tid for tid in set(local) & set(hub_tasks)
        if local[tid] != hub_tasks[tid]
    )
    entry["last_run"] = now
    state[account_id] = entry
    atomic_write_json(state_path, state)
    result = {
        "skipped": False,
        "checked": len(set(local) | set(hub_tasks)),
        "missing_local": missing_local,
        "missing_hub": missing_hub,
        "status_mismatch": status_mismatch,
    }
    if missing_local or missing_hub or status_mismatch:
        log_fn(
            "center_ledger account=%s: doi chieu lech (thieu local=%d, "
            "thieu hub=%d, lech trang thai=%d)"
            % (account_id, len(missing_local), len(missing_hub),
               len(status_mismatch))
        )
        alert_fn("center_reconcile_mismatch", account_id, {
            "missing_local": len(missing_local),
            "missing_hub": len(missing_hub),
            "status_mismatch": len(status_mismatch),
        })
    else:
        log_fn("center_ledger account=%s: doi chieu khop (%d viec)"
               % (account_id, result["checked"]))
    return result

"""Canh bao ket phia Muse (Dot 4, 28/11; sua bo cuc that 29/11):
doc outbox ton dong va dead-letter theo bo cuc runtime that
(center_outbox.jsonl chung, cursor {"line": N},
center_outbox_dead.jsonl chung), ghi center_stuck_alerts.json."""
import json
import time
from pathlib import Path


def _load_cursor(root, account):
    path = Path(root) / "center_outbox_cursors" / ("%s.json" % account)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if isinstance(data, dict):
        for key in ("line", "cursor"):
            value = data.get(key)
            if isinstance(value, int) and not isinstance(value, bool) \
                    and value >= 0:
                return value
    return 0


def _read_jsonl_rows(path):
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return [], 0, 0
    rows = []
    invalid = 0
    for line_no, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            invalid += 1
            continue
        if not isinstance(row, dict):
            invalid += 1
            continue
        rows.append((line_no, row))
    return rows, len(lines), invalid


def check(root, account, now=None):
    root = Path(root)
    now = now or time.time()
    alerts = []
    cursor = _load_cursor(root, account)
    rows, total, invalid = _read_jsonl_rows(root / "center_outbox.jsonl")
    pending = sum(1 for line_no, _row in rows if line_no > cursor)
    if pending >= 3:
        alerts.append({"kind": "outbox_pending", "pending": pending})
    dead_rows, _dead_total, _dead_invalid = _read_jsonl_rows(
        root / "center_outbox_dead.jsonl")
    dead_count = sum(
        1 for _line_no, row in dead_rows
        if row.get("account_id") in (None, account))
    if dead_count:
        alerts.append({"kind": "dead_letter", "count": dead_count})
    return {
        "account": account,
        "checked_at": now,
        "alerts": alerts,
        "outbox_total": total,
        "outbox_cursor": cursor,
        "outbox_pending": pending,
        "outbox_invalid": invalid,
        "dead_letter_count": dead_count,
    }


def write_alerts(root, account, now=None):
    result = check(root, account, now)
    out = Path(root) / "center_stuck_alerts.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    tmp.replace(out)
    return result

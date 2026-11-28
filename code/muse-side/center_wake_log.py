"""So danh thuc (Dot 7, 28/11): ghi moi luot danh thuc kem ly do
de doi chieu khi co tin trung hoac tin mat."""
import json
import time
from pathlib import Path


def record(root, account, room, reason, now=None):
    path = Path(root) / "center_wake_log.jsonl"
    row = {"at": now or time.time(), "account": account,
           "room": room, "reason": reason}
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row

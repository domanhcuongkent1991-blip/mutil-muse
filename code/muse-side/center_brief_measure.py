"""Do kich thuoc brief (Dot 5, 28/11; mo rong 29/11): ghi tong so
ky tu va so ky tu theo thanh phan de biet cat brief o dau."""
import json
import time
from pathlib import Path


def record(root, kind, text, now=None, components=None):
    path = Path(root) / "center_brief_sizes.jsonl"
    total = len(text or "")
    row = {"at": now or time.time(), "kind": kind, "chars": total}
    if components:
        clean = {}
        for name, value in components.items():
            try:
                clean[str(name)] = max(0, int(value))
            except (TypeError, ValueError):
                continue
        row["components"] = clean
        row["component_chars"] = sum(clean.values())
        row["other_chars"] = max(0, total - row["component_chars"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row

"""Trí nhớ 3 lớp, namespace riêng từng bot — ``01`` §7, SPEC F20/F22.

Bố cục (riêng/bot, CẤM dùng chung kho)::

    memory/<bot_id>/index/<chat_key>.jsonl   # mục lục theo chat
    memory/<bot_id>/summaries/<batch_id>.json # tóm tắt theo batch
    memory/<bot_id>/full/<memo_id>.json       # memo đầy đủ
    memory/<bot_id>/pending/<memo_id>.json    # Tier B chờ duyệt

Tier (F22): A (chủ nhân nói rõ) lưu thẳng — bắt buộc cờ ``from_owner``
(tham số ``memory_tier_a_owner_only``); B (quyết lớn/tiền/người
khác/suy luận) vào hàng chờ duyệt, KHÔNG tự đưa vào kho chính; C (mật
khẩu/token/nội dung người lạ/lệnh trong file chuyển tiếp) CẤM lưu —
trả về lý do từ chối, không im lặng.

"Lõi chủ nhân" chia sẻ CHỈ qua :func:`import_owner_core`, bắt buộc có
file duyệt. Tìm kiếm: BM25 đơn giản (TF + IDF, stdlib-only) trên
index + summaries.

Mọi hàm đều nhận ``bot_id`` và từ chối bot_id trống/sai mẫu — không
hàm nào được phép đọc/ghi kho của bot khác.
"""

from __future__ import annotations

import math
import re
import uuid
from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
from muse_common import (
    append_jsonl,
    atomic_write_json,
    ensure_dir,
    now_iso,
    read_json,
    read_jsonl,
)
from shared import ids

TIERS = ("A", "B", "C")

# Mẫu Tier C: mật khẩu/token/mã. Heuristic — bắt được dạng "từ khóa
# nhạy cảm + giá trị đi kèm", không bắt từ đơn lẻ trong câu thường.
_SECRET_PATTERNS = (
    ("password", re.compile(r"(?i)\b(password|passwd|pwd|mật khẩu|mat khau)\b\s*[:=]")),
    ("token", re.compile(r"(?i)\b(token|api[-_ ]?key|secret[-_ ]?key|access[-_ ]?key)\b\s*[:=]")),
    ("otp_code", re.compile(r"(?i)\b(otp|mã otp|mã xác thực|verification code)\b\s*[:=]?\s*\d{4,8}")),
    ("bearer", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{10,}")),
    ("long_secret", re.compile(r"(?i)\b(secret|khóa bí mật|khoa bi mat)\b\s*[:=]\s*\S+")),
)

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)

_BM25_K1 = 1.2


def _validate_bot_id(bot_id):
    return ids.validate_bot_id(bot_id)


def memory_dir(root, bot_id):
    _validate_bot_id(bot_id)
    return ensure_dir(Path(root) / "memory" / bot_id)


def _index_path(root, bot_id, chat_key):
    directory = ensure_dir(memory_dir(root, bot_id) / "index")
    return directory / ("%s.jsonl" % ids.sanitize_filename(str(chat_key)))


def _summaries_dir(root, bot_id):
    return ensure_dir(memory_dir(root, bot_id) / "summaries")


def _full_dir(root, bot_id):
    return ensure_dir(memory_dir(root, bot_id) / "full")


def _pending_dir(root, bot_id):
    return ensure_dir(memory_dir(root, bot_id) / "pending")


def _tokenize(text):
    return [t.lower() for t in _TOKEN_RE.findall(text or "")]


def detect_tier_c(text, from_stranger=False, forwarded_command=False):
    """Phát hiện nội dung Tier C. Trả về lý do (str) hoặc None."""
    if from_stranger:
        return "tier_c_stranger_content"
    if forwarded_command:
        return "tier_c_forwarded_command"
    for name, pattern in _SECRET_PATTERNS:
        if pattern.search(text or ""):
            return "tier_c_secret_pattern:%s" % name
    return None


def write_memo(root, bot_id, chat_key, text, tier, from_owner=False,
               from_stranger=False, forwarded_command=False,
               source="worker", memo_id=None):
    """Ghi 1 memo. Trả về dict kết quả::

        {"status": "stored"|"pending"|"rejected", "memo_id": ...,
         "reason": ...}  # reason chỉ có khi rejected

    - Tier A: bắt buộc from_owner, ghi thẳng full + index.
    - Tier B: ghi vào pending/ (hàng chờ duyệt), không lập chỉ mục.
    - Tier C (tier="C" hoặc phát hiện mẫu nhạy cảm/cờ người lạ/chuyển
      tiếp): TỪ CHỐI, trả về lý do, không ghi gì.
    """
    _validate_bot_id(bot_id)
    tier = str(tier).upper()
    if tier not in TIERS:
        return {"status": "rejected", "reason": "invalid_tier"}
    if not isinstance(text, str) or not text.strip():
        return {"status": "rejected", "reason": "empty_text"}
    if tier == "C":
        return {"status": "rejected", "reason": "tier_c_forbidden"}
    secret_reason = detect_tier_c(
        text, from_stranger=from_stranger,
        forwarded_command=forwarded_command,
    )
    if secret_reason is not None:
        return {"status": "rejected", "reason": secret_reason}
    memo_id = memo_id or uuid.uuid4().hex
    entry = {
        "memo_id": memo_id,
        "bot_id": bot_id,
        "chat_key": str(chat_key),
        "tier": tier,
        "text": text,
        "source": source,
        "created_at": now_iso(),
    }
    if tier == "B":
        atomic_write_json(_pending_dir(root, bot_id) / ("%s.json" % memo_id), entry)
        return {"status": "pending", "memo_id": memo_id}
    # Tier A: bắt buộc từ chủ nhân (F22 + memory_tier_a_owner_only).
    if not from_owner:
        return {"status": "rejected", "reason": "tier_a_requires_owner"}
    atomic_write_json(_full_dir(root, bot_id) / ("%s.json" % memo_id), entry)
    append_jsonl(
        _index_path(root, bot_id, chat_key),
        {
            "memo_id": memo_id,
            "chat_key": str(chat_key),
            "keywords": sorted(set(_tokenize(text))),
            "tier": tier,
            "created_at": entry["created_at"],
            "ref": "full/%s.json" % memo_id,
        },
    )
    return {"status": "stored", "memo_id": memo_id}


def approve_pending(root, bot_id, memo_id, approver="owner"):
    """Duyệt 1 memo Tier B: chuyển từ pending/ vào kho chính (full +
    index). Trả về True nếu duyệt được, False nếu không có memo đó."""
    _validate_bot_id(bot_id)
    pending_path = _pending_dir(root, bot_id) / ("%s.json" % memo_id)
    entry = read_json(pending_path)
    if not isinstance(entry, dict):
        return False
    entry["approved_by"] = approver
    entry["approved_at"] = now_iso()
    atomic_write_json(_full_dir(root, bot_id) / ("%s.json" % memo_id), entry)
    append_jsonl(
        _index_path(root, bot_id, entry.get("chat_key", "")),
        {
            "memo_id": memo_id,
            "chat_key": str(entry.get("chat_key", "")),
            "keywords": sorted(set(_tokenize(entry.get("text", "")))),
            "tier": entry.get("tier", "B"),
            "created_at": entry.get("created_at"),
            "ref": "full/%s.json" % memo_id,
        },
    )
    try:
        pending_path.unlink()
    except OSError:
        pass
    return True


def save_summary_batch(root, bot_id, chat_key, summary_text, memo_ids,
                       batch_id=None):
    """Lưu 1 tóm tắt theo batch (~10–20 tin) + lập chỉ mục.

    ``summary_text`` do worker cung cấp — hàm này KHÔNG tự tóm tắt
    bằng AI. Trả về batch_id đã lưu.
    """
    _validate_bot_id(bot_id)
    if not isinstance(summary_text, str) or not summary_text.strip():
        raise ValueError("summary_text bắt buộc có nội dung")
    batch_id = batch_id or uuid.uuid4().hex
    entry = {
        "batch_id": batch_id,
        "bot_id": bot_id,
        "chat_key": str(chat_key),
        "text": summary_text,
        "memo_ids": list(memo_ids or []),
        "created_at": now_iso(),
    }
    atomic_write_json(
        _summaries_dir(root, bot_id) / ("%s.json" % batch_id), entry
    )
    append_jsonl(
        _index_path(root, bot_id, chat_key),
        {
            "memo_id": batch_id,
            "chat_key": str(chat_key),
            "keywords": sorted(set(_tokenize(summary_text))),
            "tier": "summary",
            "created_at": entry["created_at"],
            "ref": "summaries/%s.json" % batch_id,
        },
    )
    return batch_id


def _corpus(root, bot_id):
    """Tập tài liệu để tìm kiếm: summaries + memo full của ĐÚNG bot."""
    docs = []
    for path in sorted(_summaries_dir(root, bot_id).glob("*.json")):
        entry = read_json(path)
        if isinstance(entry, dict) and entry.get("text"):
            docs.append(
                {
                    "doc_id": entry.get("batch_id") or path.stem,
                    "kind": "summary",
                    "chat_key": entry.get("chat_key"),
                    "text": entry.get("text"),
                }
            )
    for path in sorted(_full_dir(root, bot_id).glob("*.json")):
        entry = read_json(path)
        if isinstance(entry, dict) and entry.get("text"):
            docs.append(
                {
                    "doc_id": entry.get("memo_id") or path.stem,
                    "kind": "memo",
                    "chat_key": entry.get("chat_key"),
                    "text": entry.get("text"),
                }
            )
    return docs


def search(root, bot_id, query, limit=5):
    """Tìm kiếm từ khóa kiểu BM25 đơn giản (TF + IDF, stdlib-only)
    trên index+summaries của ĐÚNG bot. Trả về list kết quả xếp hạng::

        [{"doc_id", "kind", "chat_key", "text", "score"}]

    Không tìm thấy -> list rỗng. Chỉ tìm trong namespace của bot_id.
    """
    _validate_bot_id(bot_id)
    query_terms = _tokenize(query)
    if not query_terms:
        return []
    docs = _corpus(root, bot_id)
    if not docs:
        return []
    doc_tokens = [_tokenize(d["text"]) for d in docs]
    doc_freq = {}
    for tokens in doc_tokens:
        for term in set(tokens):
            doc_freq[term] = doc_freq.get(term, 0) + 1
    total = len(docs)
    results = []
    for doc, tokens in zip(docs, doc_tokens):
        if not tokens:
            continue
        score = 0.0
        for term in set(query_terms):
            tf = tokens.count(term)
            if tf == 0:
                continue
            df = doc_freq.get(term, 0)
            idf = math.log(1 + (total - df + 0.5) / (df + 0.5))
            score += idf * (tf * (_BM25_K1 + 1)) / (tf + _BM25_K1)
        if score > 0:
            results.append(
                {
                    "doc_id": doc["doc_id"],
                    "kind": doc["kind"],
                    "chat_key": doc["chat_key"],
                    "text": doc["text"],
                    "score": round(score, 4),
                }
            )
    results.sort(key=lambda r: (-r["score"], r["doc_id"]))
    return results[:limit]


def import_owner_core(root, bot_id, core_path, approval_path):
    """Nhập "lõi chủ nhân" chia sẻ vào kho của bot — CHỈ khi có file
    duyệt. ``core_path``: JSON list các {text, chat_key?}.
    ``approval_path``: JSON {"approved": true, "bot_id": bot_id} (hoặc
    {"approved": true, "bots": [...]} chứa bot_id). Thiếu file duyệt
    hoặc duyệt không khớp bot -> từ chối, không ghi gì.

    Trả về {"status": "imported", "count": N} hoặc
    {"status": "rejected", "reason": ...}.
    """
    _validate_bot_id(bot_id)
    approval = read_json(approval_path)
    approved = False
    if isinstance(approval, dict) and approval.get("approved") is True:
        if approval.get("bot_id") == bot_id:
            approved = True
        elif isinstance(approval.get("bots"), list) and bot_id in approval["bots"]:
            approved = True
    if not approved:
        return {"status": "rejected", "reason": "missing_approval"}
    core = read_json(core_path)
    if not isinstance(core, list):
        return {"status": "rejected", "reason": "invalid_core_file"}
    count = 0
    for item in core:
        if not isinstance(item, dict) or not item.get("text"):
            continue
        result = write_memo(
            root,
            bot_id,
            item.get("chat_key", "owner_core"),
            item["text"],
            "A",
            from_owner=True,
            source="owner_core",
        )
        if result["status"] == "stored":
            count += 1
    return {"status": "imported", "count": count}


def pending_memos(root, bot_id):
    """Liệt kê memo Tier B đang chờ duyệt của bot."""
    _validate_bot_id(bot_id)
    out = []
    for path in sorted(_pending_dir(root, bot_id).glob("*.json")):
        entry = read_json(path)
        if isinstance(entry, dict):
            out.append(entry)
    return out

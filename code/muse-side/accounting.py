"""Kế toán lượt thức/token theo bot + đếm cục bộ Zalo — ``01`` §8, ``02`` §5.

Sổ kế toán: ``accounting/<bot_id>/daily.jsonl``, 1 dòng/lượt thức::

    {date, wake_id, lane, trigger, est_tokens, coverage,
     est_tokens_x3_3}

- "Ngày" = 06:00–06:00 giờ Asia/Saigon (UTC+7 cố định).
- ``coverage`` luôn là ``"measured-30pct"`` + kèm ``est_tokens_x3_3``
  (nhân hệ số ~3,3 — file thống kê chỉ bắt ~30% mức thật, chẩn đoán
  06/11). CẤM báo số đo mà không ghi rõ khung đo + hệ số.
- ``est_tokens`` có thể là None (chưa đối chiếu thống kê) — khi đó
  ``est_tokens_x3_3`` cũng là None, không bịa số.
- Lượt kiểm tra sức khỏe / fetch / giao xưởng KHÔNG tính là lượt thức.

Ngưỡng mềm D2: số chốt đọc từ trường ``soft_limit_wakes_per_day``
(file ``limits/<bot_id>.json`` do người vận hành ghi từ registry, hoặc
trường cùng tên trong ``config/<bot_id>.json``). Chưa có số thì KHÔNG
chặn, chỉ đo.

Đếm cục bộ Zalo: ``accounting/<bot_id>/zalo_counters.json``
(tmp+rename): ``received``/``sent``/``count_429``/``group_count``.
Chu kỳ tháng dương lịch (GIẢ ĐỊNH TẠM THỜI — chưa kiểm chứng Zalo
reset quota khi nào). Cảnh báo 80% của 3000 (SUY LUẬN) 1 lần/tháng.
Mọi số này là "ước tính cục bộ, chưa kiểm chứng với Zalo".
"""

from __future__ import annotations

from datetime import datetime, time as dt_time, timedelta
from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
from muse_common import (
    SAIGON_TZ,
    append_jsonl,
    atomic_write_json,
    ensure_dir,
    now_iso,
    read_json,
    read_jsonl,
)
from shared import ids

COVERAGE = "measured-30pct"
ESTIMATE_FACTOR = 3.3  # hệ số chẩn đoán 06/11: thống kê bắt ~30%
DAY_START_HOUR = 6  # ngày kế toán bắt đầu 06:00 Asia/Saigon
TRIGGERS = ("new", "rewake", "manual")

ZALO_MONTHLY_QUOTA = 3000  # gói BASIC (chưa kiểm chứng theo bot/tài khoản)
ZALO_WARN_FRACTION = 0.8  # SUY LUẬN: cảnh báo ở 80%


def _accounting_dir(root, bot_id):
    ids.validate_bot_id(bot_id)
    return ensure_dir(Path(root) / "accounting" / bot_id)


def business_date(moment=None):
    """Ngày kế toán (YYYY-MM-DD) của 1 thời điểm: 06:00–06:00
    Asia/Saigon. ``moment``: datetime có múi giờ (mặc định: bây giờ).
    Trước 06:00 thì thuộc ngày hôm trước."""
    if moment is None:
        moment = datetime.now(tz=SAIGON_TZ)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=SAIGON_TZ)
    local = moment.astimezone(SAIGON_TZ)
    day = local.date()
    if local.time() < dt_time(DAY_START_HOUR, 0):
        day = day - timedelta(days=1)
    return day.isoformat()


def _month_key(moment=None):
    if moment is None:
        moment = datetime.now(tz=SAIGON_TZ)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=SAIGON_TZ)
    local = moment.astimezone(SAIGON_TZ)
    return "%04d-%02d" % (local.year, local.month)


def record_wake(root, bot_id, wake_id, lane, trigger, est_tokens=None,
                at=None, moment=None):
    """Ghi 1 lượt thức vào sổ. Trả về dòng đã ghi."""
    if trigger not in TRIGGERS:
        raise ValueError("trigger phải là một trong %s" % (TRIGGERS,))
    if moment is None and at is not None:
        from muse_common import parse_iso

        moment = parse_iso(at)
    entry = {
        "date": business_date(moment),
        "wake_id": wake_id,
        "lane": lane,
        "trigger": trigger,
        "est_tokens": est_tokens,
        "coverage": COVERAGE,
        "est_tokens_x3_3": (
            round(est_tokens * ESTIMATE_FACTOR, 1)
            if isinstance(est_tokens, (int, float))
            else None
        ),
        "at": now_iso() if at is None else at,
    }
    append_jsonl(_accounting_dir(root, bot_id) / "daily.jsonl", entry)
    return entry


def read_daily(root, bot_id):
    """Đọc toàn bộ sổ kế toán của bot."""
    ids.validate_bot_id(bot_id)
    path = Path(root) / "accounting" / bot_id / "daily.jsonl"
    entries, _skipped = read_jsonl(path)
    return [e for e in entries if isinstance(e, dict)]


def count_wakes(root, bot_id, date=None, moment=None):
    """Số lượt thức trong 1 ngày kế toán (mặc định: ngày hiện tại)."""
    target = date or business_date(moment)
    return sum(1 for e in read_daily(root, bot_id) if e.get("date") == target)


def soft_limit(root, bot_id):
    """Số chốt D2 (lượt thức/ngày) hoặc None nếu chưa chốt.

    Nguồn: ``limits/<bot_id>.json`` (trường soft_limit_wakes_per_day),
    dự phòng: trường cùng tên trong ``config/<bot_id>.json``.
    """
    ids.validate_bot_id(bot_id)
    for path in (
        Path(root) / "limits" / ("%s.json" % bot_id),
        Path(root) / "config" / ("%s.json" % bot_id),
    ):
        data = read_json(path)
        if isinstance(data, dict):
            value = data.get("soft_limit_wakes_per_day")
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                return value
    return None


def check_soft_limit(root, bot_id, date=None, moment=None, limit=None):
    """(vượt_ngưỡng, số_lượt_trong_ngày, ngưỡng).

    Chưa có số chốt -> (False, count, None): chỉ đo, không chặn.
    """
    if limit is None:
        limit = soft_limit(root, bot_id)
    count = count_wakes(root, bot_id, date=date, moment=moment)
    if limit is None:
        return False, count, None
    return count >= limit, count, limit


def _counters_path(root, bot_id):
    return _accounting_dir(root, bot_id) / "zalo_counters.json"


def read_zalo_counters(root, bot_id, moment=None):
    """Đọc đếm cục bộ Zalo của tháng hiện tại (tháng khác -> số 0)."""
    ids.validate_bot_id(bot_id)
    data = read_json(_counters_path(root, bot_id))
    month = _month_key(moment)
    base = {
        "month": month,
        "received": 0,
        "sent": 0,
        "count_429": 0,
        "group_count": 0,
        "warned_80pct_month": None,
    }
    if not isinstance(data, dict) or data.get("month") != month:
        return base
    for key in ("received", "sent", "count_429", "group_count"):
        value = data.get(key)
        base[key] = value if isinstance(value, int) and value >= 0 else 0
    warned = data.get("warned_80pct_month")
    base["warned_80pct_month"] = warned if isinstance(warned, str) else None
    return base


def _save_counters(root, bot_id, counters):
    atomic_write_json(_counters_path(root, bot_id), counters)


def increment_zalo_counter(root, bot_id, field, amount=1, moment=None):
    """Tăng 1 đếm Zalo (received/sent/count_429). Tháng mới thì reset
    về 0 trước khi tăng. Trả về dict đếm mới."""
    if field not in ("received", "sent", "count_429"):
        raise ValueError("field đếm không hợp lệ: %r" % (field,))
    counters = read_zalo_counters(root, bot_id, moment=moment)
    counters[field] += amount
    _save_counters(root, bot_id, counters)
    return counters


def set_group_count(root, bot_id, count, moment=None):
    """Ghi số nhóm trong allowlist vào đếm cục bộ."""
    counters = read_zalo_counters(root, bot_id, moment=moment)
    counters["group_count"] = int(count)
    _save_counters(root, bot_id, counters)
    return counters


def zalo_total(counters):
    """Tổng tin 2 chiều (đếm CẢ 2 chiều vì chưa biết Zalo đếm chiều
    nào — UC-04)."""
    return counters.get("received", 0) + counters.get("sent", 0)


def claim_quota_warning(root, bot_id, moment=None):
    """True đúng 1 lần/tháng khi tổng đếm chạm 80% quota (2400/3000):
    lần đầu trả True và ghi dấu đã báo; các lần sau trong tháng trả
    False. Chưa chạm ngưỡng -> False."""
    counters = read_zalo_counters(root, bot_id, moment=moment)
    threshold = int(ZALO_MONTHLY_QUOTA * ZALO_WARN_FRACTION)
    if zalo_total(counters) < threshold:
        return False
    if counters.get("warned_80pct_month") == counters["month"]:
        return False
    counters["warned_80pct_month"] = counters["month"]
    _save_counters(root, bot_id, counters)
    return True


def summary(root, bot_id, date=None, moment=None):
    """Báo cáo tổng hợp 1 ngày kế toán của 1 bot: lượt thức, token/
    lượt TB + cao nhất (cả 2 dạng đo và x3.3), khung đo, hệ số."""
    target = date or business_date(moment)
    entries = [e for e in read_daily(root, bot_id) if e.get("date") == target]
    measured = [
        e["est_tokens"]
        for e in entries
        if isinstance(e.get("est_tokens"), (int, float))
    ]
    wakes = len(entries)
    if measured:
        avg = round(sum(measured) / len(measured), 1)
        peak = max(measured)
    else:
        avg = None
        peak = None
    return {
        "bot_id": bot_id,
        "date": target,
        "wakes": wakes,
        "avg_tokens_per_wake": avg,
        "max_tokens_per_wake": peak,
        "avg_tokens_per_wake_x3_3": (
            round(avg * ESTIMATE_FACTOR, 1) if avg is not None else None
        ),
        "max_tokens_per_wake_x3_3": (
            round(peak * ESTIMATE_FACTOR, 1) if peak is not None else None
        ),
        "measured_wakes": len(measured),
        "coverage": COVERAGE,
        "factor": ESTIMATE_FACTOR,
    }


def summary_all(root, bot_ids, date=None, moment=None):
    """Báo cáo tổng hợp mọi bot (mỗi bot 1 dòng summary)."""
    return [summary(root, bot_id, date=date, moment=moment) for bot_id in bot_ids]

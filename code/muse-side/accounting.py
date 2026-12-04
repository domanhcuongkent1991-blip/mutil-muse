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

Bậc 0 mở rộng (04/12/2026):

- Xác minh nguồn chính thức Zalo Bot Platform (bot.zapps.me, đọc
  04/12/2026): gói Basic "Tạo tối đa 3 Bot" (trần theo tài khoản),
  "Mỗi Bot tương tác với tối đa với 50 người dùng" (theo bot),
  "Cho phép gửi tối đa 3.000 tin nhắn mỗi tháng" — KHÔNG ghi rõ
  theo bot hay theo tài khoản, và chữ "gửi" gợi ý chỉ tin gửi
  trong khi gói Pro ghi "gửi - nhận". Chưa xác minh được phạm vi
  3.000: giữ giả định thận trọng nhất — đếm cả 2 chiều, hạn hiệu
  lực chỉnh được theo bot (``zalo_monthly_quota`` trong
  ``limits/<bot_id>.json``; chạy 3 bot trên 1 tài khoản Basic thì
  đặt 1000/bot cho tới khi Zalo làm rõ). Cảnh báo khi đã dùng
  hoặc dự phóng cuối tháng (theo tốc độ đốt hiện tại) chạm 80%.
- Ngân sách token/lượt thức: giới hạn mềm token theo bot
  (``soft_limit_tokens_per_day``, đơn vị ước tính x3.3) + ngân
  sách toàn hệ (``limits/token_budget.json``:
  ``daily_wakes_total``/``daily_tokens_total``) + ngân sách theo
  tài khoản trung tâm (``limits/center-<account_id>.json``:
  ``daily_wakes``/``daily_est_tokens``, dự phòng khóa
  ``account_daily_wakes``/``account_daily_est_tokens`` trong
  ``token_budget.json``). Chưa đặt số thì chỉ đo, không chặn;
  vượt ngưỡng thì cảnh báo 1 lần/ngày, không tự chặn cứng.
- Lượt thức tài khoản trung tâm ghi ở
  ``accounting-accounts/<account_id>/daily.jsonl``, khử trùng
  theo ``wake_id`` trong ngày; token ước tính theo brief trung vị
  đo 04/12/2026 (chat ~11.600, việc ~1.600 token — SUY LUẬN).
"""

from __future__ import annotations

import calendar
import contextlib
import fcntl
import os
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

# Token ước tính mỗi lượt thức tài khoản trung tâm (SUY LUẬN từ số
# đo 04/12/2026: brief chat trung vị 29.071 ký tự, brief việc
# ~4.000 ký tự, quy đổi 2,5 ký tự/token).
ACCOUNT_CHAT_BRIEF_EST_TOKENS = 11600
ACCOUNT_TASK_BRIEF_EST_TOKENS = 1600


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


@contextlib.contextmanager
def _counters_lock(root, bot_id):
    """Flock quanh đọc-sửa-ghi đếm Zalo: fetcher (received) và
    sender (sent) cùng ghi 1 file; không khóa thì mất cập nhật
    hoặc cảnh báo quota bị nhận 2 lần."""
    lock_path = _accounting_dir(root, bot_id) / "zalo_counters.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def increment_zalo_counter(root, bot_id, field, amount=1, moment=None):
    """Tăng 1 đếm Zalo (received/sent/count_429). Tháng mới thì reset
    về 0 trước khi tăng. Trả về dict đếm mới."""
    if field not in ("received", "sent", "count_429"):
        raise ValueError("field đếm không hợp lệ: %r" % (field,))
    with _counters_lock(root, bot_id):
        counters = read_zalo_counters(root, bot_id, moment=moment)
        counters[field] += amount
        _save_counters(root, bot_id, counters)
        return counters


def set_group_count(root, bot_id, count, moment=None):
    """Ghi số nhóm trong allowlist vào đếm cục bộ."""
    with _counters_lock(root, bot_id):
        counters = read_zalo_counters(root, bot_id, moment=moment)
        counters["group_count"] = int(count)
        _save_counters(root, bot_id, counters)
        return counters


def zalo_total(counters):
    """Tổng tin 2 chiều (đếm CẢ 2 chiều vì chưa biết Zalo đếm chiều
    nào — UC-04)."""
    return counters.get("received", 0) + counters.get("sent", 0)


def zalo_quota_limit(root, bot_id):
    """Hạn quota hiệu lực của bot: ``zalo_monthly_quota`` trong
    ``limits/<bot_id>.json`` (số nguyên dương) hoặc mặc định 3000.
    Đặt thấp hơn khi nhiều bot dùng chung 1 tài khoản Zalo Basic
    (phạm vi 3.000 chưa xác minh — xem docstring module)."""
    ids.validate_bot_id(bot_id)
    data = read_json(Path(root) / "limits" / ("%s.json" % bot_id))
    if isinstance(data, dict):
        value = data.get("zalo_monthly_quota")
        if isinstance(value, int) and not isinstance(value, bool) \
                and value > 0:
            return value
    return ZALO_MONTHLY_QUOTA


def quota_projection(counters, moment=None, limit=None):
    """Dự phóng quota cuối tháng theo tốc độ đốt hiện tại.

    ``projected = used * số_ngày_trong_tháng / ngày_đã_trôi``
    (ngày đã trôi tối thiểu 1 để đầu tháng không phóng đại vô hạn;
    SUY LUẬN). Cảnh báo khi đã dùng hoặc dự phóng chạm 80% hạn."""
    if limit is None:
        limit = ZALO_MONTHLY_QUOTA
    if moment is None:
        moment = datetime.now(tz=SAIGON_TZ)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=SAIGON_TZ)
    local = moment.astimezone(SAIGON_TZ)
    days_in_month = calendar.monthrange(local.year, local.month)[1]
    elapsed_days = (local.day - 1) + (
        local.hour * 3600 + local.minute * 60 + local.second) / 86400.0
    used = zalo_total(counters)
    projected = round(used * days_in_month / max(elapsed_days, 1.0))
    threshold = limit * ZALO_WARN_FRACTION
    return {
        "used": used,
        "limit": limit,
        "pct": (used * 100 // limit if limit else 0),
        "projected": projected,
        "projected_pct": (projected * 100 // limit if limit else 0),
        "warn": used >= threshold,
        "warn_projected": projected >= threshold,
        "received": counters.get("received", 0),
        "sent": counters.get("sent", 0),
        "count_429": counters.get("count_429", 0),
    }


def claim_quota_warning_detail(root, bot_id, moment=None):
    """Nhận quyền cảnh báo quota đúng 1 lần/tháng: trả về chi tiết
    dự phóng khi lần đầu chạm ngưỡng (đã dùng hoặc dự phóng >=
    80% hạn hiệu lực), None khi chưa chạm hoặc đã báo tháng này."""
    with _counters_lock(root, bot_id):
        counters = read_zalo_counters(root, bot_id, moment=moment)
        detail = quota_projection(
            counters, moment=moment,
            limit=zalo_quota_limit(root, bot_id))
        if not (detail["warn"] or detail["warn_projected"]):
            return None
        if counters.get("warned_80pct_month") == counters["month"]:
            return None
        counters["warned_80pct_month"] = counters["month"]
        _save_counters(root, bot_id, counters)
        detail["bot_id"] = bot_id
        detail["month"] = counters["month"]
        detail["reason"] = "used" if detail["warn"] else "projected"
        return detail


def claim_quota_warning(root, bot_id, moment=None):
    """True đúng 1 lần/tháng khi tổng đếm hoặc dự phóng cuối tháng
    chạm 80% hạn quota hiệu lực: lần đầu trả True và ghi dấu đã
    báo; các lần sau trong tháng trả False."""
    return claim_quota_warning_detail(root, bot_id, moment=moment) \
        is not None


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


# --- Ngân sách token/lượt thức (bậc 0 mở rộng, 04/12/2026) ---


def _positive_int(value):
    if isinstance(value, int) and not isinstance(value, bool) \
            and value > 0:
        return value
    return None


def _limit_field(root, bot_id, field):
    """Đọc 1 trường số nguyên dương từ limits/<bot>.json, dự phòng
    config/<bot>.json (cùng mẫu soft_limit)."""
    for path in (
        Path(root) / "limits" / ("%s.json" % bot_id),
        Path(root) / "config" / ("%s.json" % bot_id),
    ):
        data = read_json(path)
        if isinstance(data, dict):
            value = _positive_int(data.get(field))
            if value is not None:
                return value
    return None


def token_soft_limit(root, bot_id):
    """Giới hạn mềm token/ngày của bot (đơn vị ước tính x3.3) hoặc
    None nếu chưa đặt (chỉ đo, không cảnh báo)."""
    ids.validate_bot_id(bot_id)
    return _limit_field(root, bot_id, "soft_limit_tokens_per_day")


def system_budget(root):
    """Ngân sách toàn hệ từ ``limits/token_budget.json``:
    {daily_wakes_total, daily_tokens_total, account_daily_wakes,
    account_daily_est_tokens} — trường thiếu/hỏng -> None."""
    data = read_json(Path(root) / "limits" / "token_budget.json")
    out = {
        "daily_wakes_total": None,
        "daily_tokens_total": None,
        "account_daily_wakes": None,
        "account_daily_est_tokens": None,
    }
    if isinstance(data, dict):
        for key in out:
            out[key] = _positive_int(data.get(key))
    return out


def daily_token_totals(root, bot_id, date=None, moment=None):
    """Tổng 1 ngày kế toán của bot: lượt thức, lượt có đo token,
    tổng token ước tính x3.3 (chỉ cộng lượt đo được)."""
    target = date or business_date(moment)
    entries = [e for e in read_daily(root, bot_id)
               if e.get("date") == target]
    tokens = sum(
        e["est_tokens_x3_3"] for e in entries
        if isinstance(e.get("est_tokens_x3_3"), (int, float)))
    measured = sum(
        1 for e in entries
        if isinstance(e.get("est_tokens_x3_3"), (int, float)))
    return {
        "bot_id": bot_id,
        "date": target,
        "wakes": len(entries),
        "measured_wakes": measured,
        "tokens_x3_3": round(tokens, 1),
        "coverage": COVERAGE,
        "factor": ESTIMATE_FACTOR,
    }


def check_token_budget(root, bot_ids, date=None, moment=None):
    """Đối chiếu lượt thức/token hôm nay với ngân sách đã đặt.

    Trả về {date, wakes_total, tokens_x3_3_total, per_bot, over} —
    ``over`` là danh sách khóa vượt ngưỡng ("bot:<id>:tokens",
    "system:wakes", "system:tokens"); chưa đặt ngân sách thì
    ``over`` rỗng (chỉ đo). Không chặn gì ở đây — caller cảnh báo."""
    target = date or business_date(moment)
    per_bot = {}
    wakes_total = 0
    tokens_total = 0.0
    over = []
    for bot_id in bot_ids:
        totals = daily_token_totals(root, bot_id, date=target)
        limit = token_soft_limit(root, bot_id)
        totals["token_limit"] = limit
        totals["over_tokens"] = bool(
            limit is not None and totals["tokens_x3_3"] >= limit)
        if totals["over_tokens"]:
            over.append("bot:%s:tokens" % bot_id)
        per_bot[bot_id] = totals
        wakes_total += totals["wakes"]
        tokens_total += totals["tokens_x3_3"]
    budget = system_budget(root)
    if budget["daily_wakes_total"] is not None \
            and wakes_total >= budget["daily_wakes_total"]:
        over.append("system:wakes")
    if budget["daily_tokens_total"] is not None \
            and tokens_total >= budget["daily_tokens_total"]:
        over.append("system:tokens")
    return {
        "date": target,
        "wakes_total": wakes_total,
        "tokens_x3_3_total": round(tokens_total, 1),
        "per_bot": per_bot,
        "budget": budget,
        "over": over,
        "coverage": COVERAGE,
        "factor": ESTIMATE_FACTOR,
    }


def claim_budget_warning(root, key, date=None, moment=None):
    """True đúng 1 lần/ngày cho 1 khóa cảnh báo ngân sách (marker
    ``accounting/budget_alerted/<key>__<date>.json``)."""
    target = date or business_date(moment)
    marker = ensure_dir(Path(root) / "accounting" / "budget_alerted") / (
        "%s__%s.json" % (ids.sanitize_filename(key), target))
    if marker.exists():
        return False
    atomic_write_json(marker, {"key": key, "date": target})
    return True


# --- Lượt thức tài khoản trung tâm (bậc 0 mở rộng, 04/12/2026) ---


def _account_dir(root, account_id):
    ids.validate_bot_id(account_id)
    return ensure_dir(Path(root) / "accounting-accounts" / account_id)


def read_account_daily(root, account_id):
    """Đọc sổ lượt thức của tài khoản trung tâm."""
    ids.validate_bot_id(account_id)
    path = Path(root) / "accounting-accounts" / account_id / "daily.jsonl"
    entries, _skipped = read_jsonl(path)
    return [e for e in entries if isinstance(e, dict)]


def record_account_wake(root, account_id, wake_id, lane,
                        est_tokens=None, moment=None):
    """Ghi 1 lượt thức tài khoản trung tâm, khử trùng theo
    ``wake_id`` trong cùng ngày kế toán (re-wake cùng wake_id
    không đếm 2 lần). ``est_tokens`` None -> ước tính theo brief
    trung vị của lane (chat/việc). Trả về dòng đã ghi hoặc None
    nếu wake_id đã có trong ngày."""
    target = business_date(moment)
    for entry in read_account_daily(root, account_id):
        if entry.get("date") == target \
                and entry.get("wake_id") == wake_id:
            return None
    if est_tokens is None:
        est_tokens = (
            ACCOUNT_CHAT_BRIEF_EST_TOKENS if lane == "chat"
            else ACCOUNT_TASK_BRIEF_EST_TOKENS)
        coverage = "estimated-brief-median"
    else:
        coverage = "provided"
    entry = {
        "date": target,
        "wake_id": wake_id,
        "lane": lane,
        "est_tokens": est_tokens,
        "coverage": coverage,
        "at": now_iso(),
    }
    append_jsonl(_account_dir(root, account_id) / "daily.jsonl", entry)
    return entry


def account_budget(root, account_id):
    """Ngân sách ngày của tài khoản trung tâm: ưu tiên
    ``limits/center-<account_id>.json`` (daily_wakes/
    daily_est_tokens), dự phòng khóa account_* trong
    ``limits/token_budget.json``. Chưa đặt -> None (chỉ đo)."""
    ids.validate_bot_id(account_id)
    data = read_json(
        Path(root) / "limits" / ("center-%s.json" % account_id))
    wakes = tokens = None
    if isinstance(data, dict):
        wakes = _positive_int(data.get("daily_wakes"))
        tokens = _positive_int(data.get("daily_est_tokens"))
    if wakes is None or tokens is None:
        budget = system_budget(root)
        if wakes is None:
            wakes = budget["account_daily_wakes"]
        if tokens is None:
            tokens = budget["account_daily_est_tokens"]
    return {"daily_wakes": wakes, "daily_est_tokens": tokens}


def check_account_budget(root, account_id, date=None, moment=None):
    """Đối chiếu lượt thức/token ước tính hôm nay của tài khoản
    với ngân sách đã đặt. Không chặn — caller cảnh báo."""
    target = date or business_date(moment)
    entries = [e for e in read_account_daily(root, account_id)
               if e.get("date") == target]
    tokens = sum(
        e["est_tokens"] for e in entries
        if isinstance(e.get("est_tokens"), (int, float)))
    budget = account_budget(root, account_id)
    return {
        "account_id": account_id,
        "date": target,
        "wakes": len(entries),
        "est_tokens": tokens,
        "wakes_limit": budget["daily_wakes"],
        "tokens_limit": budget["daily_est_tokens"],
        "over_wakes": bool(
            budget["daily_wakes"] is not None
            and len(entries) >= budget["daily_wakes"]),
        "over_tokens": bool(
            budget["daily_est_tokens"] is not None
            and tokens >= budget["daily_est_tokens"]),
    }

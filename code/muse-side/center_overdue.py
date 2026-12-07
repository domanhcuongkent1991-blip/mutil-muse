"""Quét việc quá hạn phía Muse — SPEC-TRUNG-TAM TT5, doc 10 §2.5.

Hook 60 giây của tài khoản chính quét việc ĐÃ KÉO VỀ (bản local,
không cần PC lúc quét): việc quá hạn -> nhắn chủ nhân 1 lần/việc/
ngày. Việc chưa kéo về thì không có bản local nên không nhắc được
cho tới khi PC bật lại.

- Quá hạn = ``now > due_at`` VÀ trạng thái không phải
  ``da-xac-nhan``/``huy``; so sánh theo thời gian tuyệt đối (quy về
  epoch), không so chuỗi giờ địa phương.
- Dung sai 15 phút (SUY LUẬN — V2-NS-07): chỉ nhắc khi quá hạn hơn
  15 phút; trong khoảng dung sai thì UI (đồng hồ PC) là nguồn hiển
  thị chính.
- 'Ngày' cho chống lặp = ngày theo Asia/Saigon. Chống lặp bằng file
  ``center/overdue_reported.json`` (ghi ``task_id`` + ngày).
- Kênh nhắn (K4): hàm này ghi 1 dòng vào hàng chờ cảnh báo
  ``center/overdue_alerts.jsonl`` + gọi ``alert_fn`` (log hook).
  Việc gửi tin thật tới chủ nhân qua K4 do tầng gửi đảm nhiệm (K4
  gửi hiện chưa có trong codebase — xem báo cáo T2); hàng chờ này
  là đầu vào cho tầng đó, không tự bịa đường gửi.
- CẤM log nội dung việc/tin. Log mỗi lần quét: số việc đã kiểm,
  số quá hạn, số vừa nhắc (chỉ task_id dạng rút gọn trong log chi
  tiết — xem ``short_id``).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
import center_dispatcher
import center_fetcher
from muse_common import (
    SAIGON_TZ,
    append_jsonl,
    atomic_write_json,
    ensure_dir,
    iso_to_epoch,
    now_epoch,
    now_iso,
    read_json,
    short_id,
)

OVERDUE_TOLERANCE_SECONDS = 900  # dung sai 15 phút (SUY LUẬN — V2-NS-07)
TERMINAL_STATUSES = ("da-xac-nhan", "huy", "da-xoa")


def _default_log(message):
    print(message, flush=True)


def _default_alert(kind, account_id, detail):
    print("ALERT kind=%s account=%s detail=%s"
          % (kind, account_id, detail), flush=True)


def _saigon_date(now):
    """Ngày theo Asia/Saigon cho chống lặp (TT5)."""
    return datetime.fromtimestamp(now, tz=SAIGON_TZ).strftime("%Y-%m-%d")


def _reported_path(root):
    return Path(root) / "center" / "overdue_reported.json"


def _load_reported(root):
    data = read_json(_reported_path(root))
    if isinstance(data, dict):
        return {
            str(k): v for k, v in data.items()
            if isinstance(v, str)
        }
    return {}


def _save_reported(root, reported):
    atomic_write_json(_reported_path(root), reported)


def _default_notify(root, account_id, task_info, log_fn):
    """Ghi cảnh báo quá hạn vào hàng chờ K4 (file local) để tầng gửi
    K4 đọc và nhắn chủ nhân. ``task_info`` chỉ mang metadata + tiêu
    đề việc (cần để soạn tin nhắn); không mang body việc."""
    append_jsonl(
        Path(root) / "center" / "overdue_alerts.jsonl",
        {
            "at": now_iso(),
            "account_id": account_id,
            "task_id": task_info["task_id"],
            "title": task_info["title"],
            "assigned_to": task_info["assigned_to"],
            "reported_by": task_info.get("reported_by", []),
            "due_at": task_info["due_at"],
            "overdue_seconds": task_info["overdue_seconds"],
            "date": task_info["date"],
        },
    )
    log_fn("center_overdue account=%s: ghi hang cho K4 cho viec %s"
           % (account_id, short_id(task_info["task_id"])))


def scan(root, account_id=None, now=None, notify_fn=None, log_fn=None,
         alert_fn=None):
    """Quét 1 lần. ``account_id`` None = quét mọi tài khoản có cấu
    hình trung tâm (thường chỉ tài khoản chính chạy hook 60s).
    Trả về dict thống kê (chỉ số đếm)."""
    log_fn = log_fn or _default_log
    alert_fn = alert_fn or _default_alert
    now = now_epoch() if now is None else now
    day = _saigon_date(now)
    if account_id is None:
        account_ids = center_fetcher.discover_center_accounts(root)
    else:
        account_ids = [account_id]
    reported = _load_reported(root)
    summary = {
        "checked": 0, "overdue": 0, "notified": 0, "skipped_repeat": 0,
        "heartbeat_stale": 0,
        "date": day,
    }
    for acc in account_ids:
        # (05/12) Canh bao doc lap khi nhip tim qua cu: hook 60s
        # chay doc lap voi chu ky lap ke hoach, nen dispatcher ket
        # ma hook con song thi van phat hien duoc. Duong canh bao
        # chung ton trong muc canh bao theo tai khoan + cooldown.
        try:
            import center_heartbeat
            import center_outbox
            stale = center_heartbeat.stale_check(root, acc, now=now)
            if stale is not None:
                summary["heartbeat_stale"] += 1
                center_outbox.record_alert(
                    root, acc, "heartbeat_stale",
                    "heartbeat-stale:%s:%s" % (
                        acc, stale.get("boot_id") or "unknown"),
                    "Cảnh báo: nhịp tim vận hành của tài khoản %s "
                    "đã cũ %d giây (plan_done cuối: %s)."
                    % (acc, int(stale["age_seconds"]),
                       stale.get("last_plan_done_at")),
                    detail={"age_seconds": int(stale["age_seconds"]),
                            "last_plan_done_at":
                                stale.get("last_plan_done_at"),
                            "last_poll_ok_at":
                                stale.get("last_poll_ok_at")})
        except Exception:  # noqa: BLE001 - canh bao la phu
            pass
        tasks = center_dispatcher.read_local_tasks(root)
        for item in tasks:
            record = item["record"]
            if acc not in center_dispatcher._assignee_list(
                    record.get("assigned_to")):
                continue
            status = record.get("status")
            if status in TERMINAL_STATUSES:
                continue
            due_at = record.get("due_at")
            due_epoch = iso_to_epoch(due_at) if due_at else None
            if due_epoch is None:
                continue
            summary["checked"] += 1
            if now <= due_epoch + OVERDUE_TOLERANCE_SECONDS:
                continue
            summary["overdue"] += 1
            task_id = item["task_id"]
            if reported.get(task_id) == day:
                summary["skipped_repeat"] += 1
                continue
            task_info = {
                "task_id": task_id,
                "title": record.get("title"),
                "assigned_to": record.get("assigned_to"),
                "reported_by": center_dispatcher._assignee_list(
                    record.get("reported_by")),
                "due_at": due_at,
                "overdue_seconds": int(now - due_epoch),
                "date": day,
            }
            if notify_fn is not None:
                notify_fn(task_info)
            else:
                _default_notify(root, acc, task_info, log_fn)
            alert_fn("center_overdue", acc, {
                "task_id": task_id,
                "overdue_seconds": task_info["overdue_seconds"],
            })
            reported[task_id] = day
            summary["notified"] += 1
    _save_reported(root, reported)
    log_fn(
        "center_overdue: da kiem %d viec, %d qua han, %d vua nhac, "
        "%d bo lap (ngay %s)"
        % (summary["checked"], summary["overdue"], summary["notified"],
           summary["skipped_repeat"], day)
    )
    return summary


def main(argv=None):
    """CLI: python3 center_overdue.py --root <thư mục gốc phía Muse>."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Quet viec trung tam qua han (token-free).")
    parser.add_argument("--root", default=".",
                        help="thư mục gốc phía Muse (mặc định: .)")
    parser.add_argument("--account-id", default=None,
                        help="tài khoản cần quét (mặc định: mọi tài khoản "
                             "có cấu hình)")
    args = parser.parse_args(argv)
    scan(args.root, account_id=args.account_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

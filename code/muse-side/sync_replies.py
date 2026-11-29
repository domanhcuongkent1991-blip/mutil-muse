"""Syncer đồng bộ trả lời phía Muse — kênh K2, GĐ3b (``04`` §4).

Script token-free, cùng nhịp hook fetcher (10s, hoặc gộp vào cùng lần
chạy hook sau bước fetch). Mỗi bot: đọc outbox trả lời từ cursor riêng
``sync_cursors/<bot_id>.json``, gửi các dòng chưa đồng bộ theo đợt về
receiver trên PC (cổng 8766), cursor chỉ tiến sau khi PC trả 200.

Quy tắc (``04`` §4):

- Đợt ≤50 dòng, tối đa 256KB (tạm thời). Mỗi chu kỳ tối đa 1 đợt/bot
  (tôn trọng giới hạn 1 request/2s/bot của receiver; backlog tự xả
  dần khi PC tỉnh).
- Không có dòng mới thì KHÔNG gọi HTTP.
- PC ngủ/tắt: lỗi chu kỳ đó, cursor không tiến, thử lại chu kỳ sau —
  outbox bền phía Muse nên không mất trả lời.
- Flock chống chạy chồng: chu kỳ trước chưa xong thì bỏ qua, không dồn.
- Cấu hình từng bot: ``sync-config/<bot_id>.json`` (600): endpoint +
  sync secret + cờ ``via_proxy``. CẤM dùng lại queue secret của
  fetcher. Mô phỏng dùng URL trực tiếp localhost; triển khai thật qua
  Tailscale mới dùng proxy cổng 3130 (mẫu baseline, dùng chung hàm
  dựng opener của fetcher — 1 nhà duy nhất cho quy tắc D20).
- CẤM in secret, CẤM log nội dung trả lời. Log mỗi chu kỳ: số dòng
  đã gửi/bot, cursor trước→sau, tổng số dòng outbox (để đối chiếu với
  số dòng ``replies.jsonl`` phía PC — lệch thì log + báo, không tự sửa).
- Thất bại 3 chu kỳ liên tiếp (SUY LUẬN, theo mẫu fetcher) thì báo
  1 lần tới khi có lần thành công.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import fcntl
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
import fetcher
import reply_outbox
from muse_common import (
    atomic_write_json,
    ensure_dir,
    read_json,
)
from shared import ids

SYNC_TIMEOUT_SECONDS = 15  # như fetcher (04 §2)
BATCH_MAX_LINES = 50
BATCH_MAX_BYTES = 256 * 1024
FAILURE_ALERT_AFTER = 3  # SUY LUẬN: 3 chu kỳ lỗi liên tiếp -> báo


def _default_log(message):
    print(message, flush=True)


def _default_alert(kind, bot_id, detail):
    print("ALERT kind=%s bot=%s detail=%s" % (kind, bot_id, detail), flush=True)


def load_sync_configs(root, config_dir=None):
    """Đọc mọi file cấu hình syncer. Trả về {bot_id: config}.

    File sai tên (bot_id sai mẫu) hoặc thiếu endpoint/secret thì bỏ
    qua + ghi log (không crash cả chu kỳ). Secret KHÔNG bao giờ được
    ghi log.
    """
    config_dir = Path(config_dir) if config_dir else Path(root) / "sync-config"
    configs = {}
    if not config_dir.is_dir():
        return configs
    for path in sorted(config_dir.glob("*.json")):
        bot_id = path.stem
        try:
            ids.validate_bot_id(bot_id)
        except ValueError:
            continue
        data = read_json(path)
        if not isinstance(data, dict):
            continue
        endpoint = data.get("endpoint")
        secret = data.get("sync_secret", data.get("secret"))
        if not endpoint or not secret:
            continue
        configs[bot_id] = {
            "endpoint": str(endpoint).rstrip("/"),
            "secret": secret,
            "via_proxy": bool(data.get("via_proxy", False)),
        }
    return configs


def _cursor_path(root, bot_id):
    return Path(root) / "sync_cursors" / ("%s.json" % bot_id)


def load_cursor(path):
    """Đọc cursor đồng bộ: {"line": N, "reply_key": "..."}.

    File thiếu/hỏng -> line 0 (đồng bộ từ đầu; receiver dedupe theo
    reply_key nên gửi lại không tạo trùng).
    """
    data = read_json(path)
    if isinstance(data, dict):
        line = data.get("line")
        if isinstance(line, int) and not isinstance(line, bool) and line >= 0:
            reply_key = data.get("reply_key")
            return {
                "line": line,
                "reply_key": reply_key if isinstance(reply_key, str) else None,
            }
    return {"line": 0, "reply_key": None}


def save_cursor(path, line, reply_key):
    atomic_write_json(path, {"line": line, "reply_key": reply_key})


def _sync_state_path(root, bot_id):
    return Path(root) / "sync-state" / ("%s.json" % bot_id)


def _load_failure_state(root, bot_id):
    data = read_json(_sync_state_path(root, bot_id))
    if isinstance(data, dict):
        return data
    return {"consec_failures": 0, "alerted": False}


def _save_failure_state(root, bot_id, state):
    atomic_write_json(_sync_state_path(root, bot_id), state)


def _note_failure(root, bot_id, log_fn, alert_fn):
    state = _load_failure_state(root, bot_id)
    count = int(state.get("consec_failures") or 0) + 1
    state["consec_failures"] = count
    if count >= FAILURE_ALERT_AFTER and not state.get("alerted"):
        state["alerted"] = True
        alert_fn(
            "sync_replies_failing",
            bot_id,
            {"consec_cycles": count, "hint": "PC ngu/tat hoac secret lech"},
        )
    _save_failure_state(root, bot_id, state)
    log_fn("sync bot=%s: chu ky loi lien tiep=%d" % (bot_id, count))


def _reset_failure_state(root, bot_id):
    state = _load_failure_state(root, bot_id)
    if state.get("consec_failures") or state.get("alerted"):
        _save_failure_state(
            root, bot_id, {"consec_failures": 0, "alerted": False}
        )


def _batch_size_bytes(entries):
    return len(json.dumps(
        {"entries": entries}, ensure_ascii=False).encode("utf-8"))


def select_batch(rows, max_lines=BATCH_MAX_LINES,
                 max_bytes=BATCH_MAX_BYTES):
    """Chọn đợt gửi từ các dòng chưa đồng bộ ``[(line_no, row), ...]``.

    Lấy tối đa ``max_lines`` dòng và tổng kích thước JSON đợt ≤
    ``max_bytes`` (ước lượng bằng JSON thật của đợt). Luôn lấy ít
    nhất 1 dòng nếu còn dòng (kể cả dòng đơn lẻ vượt trần — receiver
    có trần riêng của nó, dòng đó sẽ lỗi rõ ràng thay vì kẹt mãi).
    Trả về list [(line_no, row)] của đợt.
    """
    batch = []
    for line_no, row in rows:
        if len(batch) >= max_lines:
            break
        candidate = batch + [(line_no, row)]
        if batch and _batch_size_bytes([r for _n, r in candidate]) > max_bytes:
            break
        batch = candidate
    return batch


def _http_post(opener, url, secret, payload, timeout):
    """POST JSON, trả về (status, body_dict_or_None, error_text).

    status=0 nghĩa là lỗi transport. Không bao giờ đưa secret hay
    nội dung payload vào thông báo lỗi.
    """
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url, data=data,
        headers={
            "Authorization": "Bearer " + secret,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read()
        except Exception:  # noqa: BLE001 - body đọc lỗi thì coi như rỗng
            raw = b""
        status = exc.code
    except Exception as exc:  # noqa: BLE001 - mọi lỗi transport về 1 kênh
        return 0, None, "%s: %s" % (type(exc).__name__, exc)
    try:
        body = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        body = None
    return status, body if isinstance(body, dict) else None, None


def _sync_one_bot(root, bot_id, config, log_fn, alert_fn):
    """1 chu kỳ đồng bộ cho 1 bot. Trả về dict thống kê (không nội
    dung trả lời, không secret). Mọi lỗi đều cô lập trong bot này."""
    stats = {
        "bot_id": bot_id,
        "sent": 0,
        "duplicates": 0,
        "outbox_total": 0,
        "cursor_before": 0,
        "cursor_after": 0,
        "error": None,
    }
    try:
        opener = fetcher.build_opener(
            config["endpoint"], config["via_proxy"], log_fn
        )
    except RuntimeError as exc:
        stats["error"] = str(exc)
        log_fn("sync bot=%s: %s" % (bot_id, exc))
        return stats
    cursor_file = _cursor_path(root, bot_id)
    cursor = load_cursor(cursor_file)
    stats["cursor_before"] = cursor["line"]
    stats["cursor_after"] = cursor["line"]

    rows, total, skipped = reply_outbox.read_outbox(root, bot_id)
    stats["outbox_total"] = total
    if skipped:
        log_fn("sync bot=%s: bo %d dong outbox hong" % (bot_id, skipped))
    pending = [(n, r) for (n, r) in rows if n > cursor["line"]]
    if not pending:
        # Không có dòng mới thì không gọi HTTP. Cursor vẫn có thể
        # đứng sau các dòng hỏng cuối file — tiến cursor qua chúng để
        # lần sau không đọc lại mãi (dòng hỏng đã bị bỏ, không mất
        # gì thêm).
        if total > cursor["line"]:
            last_key = rows[-1][1].get("reply_key") if rows else None
            save_cursor(cursor_file, total, last_key)
            stats["cursor_after"] = total
        _reset_failure_state(root, bot_id)
        log_fn(
            "sync bot=%s: khong co dong moi, outbox=%d, cursor=%d"
            % (bot_id, total, stats["cursor_after"])
        )
        return stats

    batch = select_batch(pending)
    entries = [row for _n, row in batch]
    last_line = batch[-1][0]
    last_key = entries[-1].get("reply_key")
    url = "%s/v1/bots/%s/replies" % (config["endpoint"], bot_id)
    status, body, error = _http_post(
        opener, url, config["secret"], {"entries": entries},
        SYNC_TIMEOUT_SECONDS,
    )
    if status == 0:
        log_fn("sync bot=%s: transport loi (%s), thu lai chu ky sau"
               % (bot_id, error))
        stats["error"] = "transport"
        _note_failure(root, bot_id, log_fn, alert_fn)
        return stats
    if status != 200 or not isinstance(body, dict) or not body.get("ok"):
        log_fn("sync bot=%s: receiver status=%s" % (bot_id, status))
        stats["error"] = "http_%d" % status
        _note_failure(root, bot_id, log_fn, alert_fn)
        return stats
    # Chỉ tiến cursor SAU KHI PC trả 200. Dòng trùng (đã có trên PC)
    # vẫn tính là đã đồng bộ — cursor tiến qua cả đợt.
    save_cursor(cursor_file, last_line, last_key)
    stats["cursor_after"] = last_line
    stats["sent"] = int(body.get("accepted") or 0)
    stats["duplicates"] = int(body.get("duplicates") or 0)
    _reset_failure_state(root, bot_id)
    log_fn(
        "sync bot=%s: %d dong moi, %d duplicates, cursor %d -> %d, "
        "outbox=%d"
        % (
            bot_id,
            stats["sent"],
            stats["duplicates"],
            stats["cursor_before"],
            stats["cursor_after"],
            total,
        )
    )
    return stats


@contextlib.contextmanager
def _cycle_lock(root):
    """Flock chống chạy chồng cho cả chu kỳ (mẫu fetcher)."""
    lock_path = ensure_dir(Path(root) / "locks") / "sync_replies.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise RuntimeError("chu ky truoc chua xong")
    try:
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def run_cycle(root, config_dir=None, log_fn=None, alert_fn=None):
    """Chạy 1 chu kỳ sync cho mọi bot (song song). Trả về::

        {"skipped": bool, "bots": {bot_id: stats}, "errors": [...]}

    Chu kỳ trước chưa xong (flock bận) -> {"skipped": True}, không dồn.
    """
    log_fn = log_fn or _default_log
    alert_fn = alert_fn or _default_alert
    try:
        with _cycle_lock(root):
            return _run_cycle_locked(root, config_dir, log_fn, alert_fn)
    except RuntimeError:
        log_fn("sync: chu ky truoc chua xong, bo chu ky nay (khong don)")
        return {"skipped": True, "bots": {}, "errors": []}


def _run_cycle_locked(root, config_dir, log_fn, alert_fn):
    configs = load_sync_configs(root, config_dir)
    if not configs:
        log_fn("sync: khong co bot nao co cau hinh")
        return {"skipped": False, "bots": {}, "errors": []}
    results = {}
    errors = []
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=len(configs)
    ) as pool:
        futures = {
            pool.submit(_sync_one_bot, root, bot_id, config, log_fn,
                        alert_fn): bot_id
            for bot_id, config in configs.items()
        }
        for future in concurrent.futures.as_completed(futures):
            bot_id = futures[future]
            try:
                results[bot_id] = future.result()
            except Exception as exc:  # noqa: BLE001 - cô lập lỗi từng bot
                log_fn(
                    "sync bot=%s: loi khong ngo class=%s"
                    % (bot_id, type(exc).__name__)
                )
                results[bot_id] = {
                    "bot_id": bot_id, "sent": 0, "duplicates": 0,
                    "outbox_total": 0, "cursor_before": 0,
                    "cursor_after": 0, "error": "exception",
                }
                errors.append(bot_id)
    return {"skipped": False, "bots": results, "errors": errors}


def main(argv=None):
    """CLI: python3 sync_replies.py --root <thư mục gốc phía Muse>."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Syncer dong bo tra loi ve PC (token-free).")
    parser.add_argument("--root", default=".",
                        help="thư mục gốc phía Muse (mặc định: .)")
    parser.add_argument("--config-dir", default=None,
                        help="thư mục sync-config (mặc định: <root>/sync-config)")
    args = parser.parse_args(argv)
    result = run_cycle(args.root, config_dir=args.config_dir)
    return 0 if not result["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

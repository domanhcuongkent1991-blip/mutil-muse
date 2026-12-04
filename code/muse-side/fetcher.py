"""Fetcher phía Muse — ``04`` §2, SPEC F6 (token-free, 10s/chu kỳ).

- Đa-bot SONG SONG (ThreadPoolExecutor), timeout 15s/bot (giá trị
  baseline). Lỗi 1 bot không chặn bot khác. CẤM lấy tuần tự.
- Flock chống chạy chồng: chu kỳ trước chưa xong thì chu kỳ này bỏ
  qua (không dồn).
- Cursor riêng/bot (tmp+replace), chỉ tiến SAU KHI ghi xong đợt.
- 401/403: chỉ dừng đúng bot đó (CẤM thoát toàn bộ), cấm tiến cursor,
  cấm retry dồn; 401 kéo dài 3 chu kỳ liên tiếp (SUY LUẬN) -> báo.
- 409: đồng bộ lại ``since = floor_seq - 1`` (D8 — đồng bộ từ đúng
  floor sẽ MẤT 1 event ở floor), tối đa 1 lần/chu kỳ/bot, ghi log
  khoảng trống đã mất + báo.
- ``stale_cursor``: ghi log + báo, KHÔNG tự tiến cursor.
- Ghi file ``queues/<bot_id>/<bot_id>__<event_id>.json`` tmp+rename,
  bỏ qua file đã tồn tại; nội dung mang ``bot_id`` + ``platform``.
- Mỗi chu kỳ kéo ``/config`` + ``/health``: ghi ``config/<bot_id>.json``
  + ``paused_state/<bot_id>.json`` (tmp+rename).
- Kéo file đính kèm qua ``/files``, timeout 60s/file (SUY LUẬN), lưu
  ``files/<bot_id>/<event_key>/``, bổ sung ``muse_local_path``. Zalo
  không có file (attachments rỗng) nên bước này là dạng chung, test
  bằng file giả qua gateway.
- Cấu hình từng bot: ``fetcher-config/<bot_id>.json`` (600): endpoint
  + queue secret + đường dẫn cursor/queue + cờ ``via_proxy``. Mô
  phỏng dùng URL trực tiếp localhost; triển khai thật qua Tailscale
  mới dùng proxy cổng 3130 (mẫu baseline). CẤM dùng proxy khi endpoint
  là localhost (D20).
- Nhãn tài khoản tự khai (doc 09 §3, v0.4, MA8/MA9): cấu hình thêm
  trường tự nguyện ``account_id``; fetcher gửi kèm header
  ``X-Muse-Account: <account_id>`` trên MỌI request tới gateway, qua
  đúng hàm ``_http_get`` duy nhất. Thiếu trường hoặc nhãn sai định
  dạng (mẫu DESIGN §10) -> chạy như cũ, không gửi header (fail-open);
  sai định dạng thì log cảnh báo CHỈ ghi lớp lỗi, CẤM ghi giá trị thô
  (S25). Đường xử lý tin (dispatcher/worker/Sender) CẤM đọc trường
  nhãn để quyết định xử lý tin.
- CẤM in secret, CẤM log nội dung tin. Log mỗi chu kỳ: số event/bot,
  số file mới, cursor trước->sau.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import fcntl
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
import accounting
import retry_dead
from muse_common import (
    atomic_write_bytes,
    atomic_write_json,
    ensure_dir,
    now_iso,
    read_json,
)
from shared import ids

FETCH_TIMEOUT_SECONDS = 15  # giá trị baseline (04 §2, F6)
FILE_TIMEOUT_SECONDS = 60  # SUY LUẬN (04 §2)
QUEUE_LIMIT = 100
AUTH_FAILURE_ALERT_AFTER = 3  # SUY LUẬN: 401 kéo dài 3 chu kỳ -> báo
PROXY_PORT = 3130  # mẫu baseline: runtime proxy đổi cổng thành 3130

_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")

# Doc 09 §3 (v0.4): mẫu account_id (nhãn tài khoản tự khai) — đúng mẫu
# bắt buộc như bot_id (DESIGN §10).
ACCOUNT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


def _valid_account_label(value):
    """Nhãn tài khoản tự khai hợp lệ thì trả về chuỗi đó, sai/thiếu/
    không phải chuỗi thì None (coi như không có nhãn, fail-open MA9).
    Không log giá trị thô — hàm này không log gì cả (S25)."""
    if isinstance(value, str) and ACCOUNT_ID_RE.match(value):
        return value
    return None

_LOCALHOST_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0")


def _default_log(message):
    print(message, flush=True)


def _default_alert(kind, bot_id, detail):
    print("ALERT kind=%s bot=%s detail=%s" % (kind, bot_id, detail), flush=True)


def _is_localhost_endpoint(endpoint):
    try:
        host = urllib.parse.urlparse(endpoint).hostname or ""
    except ValueError:
        return False
    return host.lower() in _LOCALHOST_HOSTS or host.startswith("127.")


def build_opener(endpoint, via_proxy, log_fn):
    """Dựng opener urllib theo cờ via_proxy.

    - via_proxy=False hoặc endpoint là localhost -> opener trực tiếp,
      TẮT proxy môi trường (ProxyHandler({})) để không gọi proxy cho
      localhost (D20).
    - via_proxy=True + endpoint không phải localhost -> proxy runtime
      đổi cổng thành 3130 (mẫu baseline fetch_queue.py).
    """
    if not via_proxy or _is_localhost_endpoint(endpoint):
        if via_proxy and _is_localhost_endpoint(endpoint):
            log_fn(
                "fetcher: via_proxy bi bo qua cho endpoint localhost "
                "(cam dung proxy cho localhost)"
            )
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    https_proxy = os.environ.get("HTTPS_PROXY", "")
    if not https_proxy:
        raise RuntimeError("thieu HTTPS_PROXY — khong the mo duong ham Tailscale")
    base = https_proxy.rsplit(":", 1)[0]
    proxy_url = base + ":" + str(PROXY_PORT)
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
    )


def _http_get(opener, url, secret, timeout, account_label=None):
    """GET 1 URL, trả về (status, body_bytes, error_text).

    status=0 nghĩa là lỗi transport (không chạm được máy chủ).
    Không bao giờ đưa secret vào thông báo lỗi.

    account_label: nhãn tài khoản tự khai (doc 09 §3.1) — chỉ gửi
    header ``X-Muse-Account`` khi nhãn đã kiểm định (khớp mẫu DESIGN
    §10); nhãn sai định dạng thì lặng lẽ không gửi (fail-open, MA9),
    vì hàm này là điểm chặn cuối — cảnh báo sai định dạng đã ghi ở
    lúc đọc cấu hình. Gateway kiểm tra lại định dạng khi nhận.
    """
    headers = {"Authorization": "Bearer " + secret}
    if _valid_account_label(account_label) is not None:
        headers["X-Muse-Account"] = account_label
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read(), None
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
        except Exception:  # noqa: BLE001 - body đọc lỗi thì coi như rỗng
            body = b""
        return exc.code, body, None
    except Exception as exc:  # noqa: BLE001 - mọi lỗi transport về 1 kênh
        return 0, b"", "%s: %s" % (type(exc).__name__, exc)


def _gateway_get(opener, url, secret, timeout, account_label):
    """GET tới gateway, kèm header nhãn nếu có.

    Không nhãn -> gọi ``_http_get`` đúng 4 đối số như cũ (tương thích
    với caller/mock cũ chỉ biết 4 đối số); có nhãn -> truyền thêm
    nhãn đã kiểm định làm đối số thứ 5. Mọi request tới gateway đều
    đi qua hàm này, nên nhãn (nếu có) có mặt trên mọi endpoint.
    """
    if account_label is not None:
        return _http_get(opener, url, secret, timeout, account_label)
    return _http_get(opener, url, secret, timeout)


def _parse_json_body(body_bytes):
    try:
        data = json.loads(body_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def load_bot_configs(root, config_dir=None, log_fn=None):
    """Đọc mọi file cấu hình fetcher. Trả về {bot_id: config}.

    File sai tên (bot_id sai mẫu) hoặc thiếu endpoint/secret thì bỏ
    qua + ghi log (không crash cả chu kỳ). Secret KHÔNG bao giờ được
    ghi log.

    Trường ``account_id`` (doc 09 §3.2, tự nguyện ở cấp file): hợp lệ
    thì giữ trong config để gửi header nhãn; thiếu thì None (chạy như
    cũ, không gửi header); sai định dạng thì None + 1 cảnh báo CHỈ ghi
    lớp lỗi, CẤM ghi giá trị thô (S25).
    """
    log_fn = log_fn or _default_log
    config_dir = Path(config_dir) if config_dir else Path(root) / "fetcher-config"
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
        secret = data.get("queue_secret", data.get("secret"))
        if not endpoint or not secret:
            continue
        account_label = None
        raw_label = data.get("account_id")
        if raw_label is not None:
            account_label = _valid_account_label(raw_label)
            if account_label is None:
                log_fn(
                    "fetcher bot=%s: account_id sai dinh dang, bo qua "
                    "nhan (fail-open)" % bot_id
                )
        configs[bot_id] = {
            "endpoint": str(endpoint).rstrip("/"),
            "secret": secret,
            "cursor_file": data.get("cursor_file", data.get("cursor_path")),
            "queue_dir": data.get("queue_dir"),
            "via_proxy": bool(data.get("via_proxy", False)),
            "platform": data.get("platform"),
            "account_id": account_label,
        }
    return configs


def _cursor_path(root, bot_id, config):
    if config.get("cursor_file"):
        return Path(config["cursor_file"])
    return Path(root) / "cursors" / ("%s.json" % bot_id)


def _queue_dir(root, bot_id, config):
    if config.get("queue_dir"):
        return Path(config["queue_dir"])
    return Path(root) / "queues" / bot_id


def load_cursor(path):
    data = read_json(path)
    if isinstance(data, dict):
        seq = data.get("seq")
        if isinstance(seq, int) and not isinstance(seq, bool) and seq >= 0:
            return seq
    return 0


def save_cursor(path, seq):
    atomic_write_json(path, {"seq": seq})


def _fetcher_state_path(root, bot_id):
    return Path(root) / "fetcher-state" / ("%s.json" % bot_id)


def _load_auth_state(root, bot_id):
    data = read_json(_fetcher_state_path(root, bot_id))
    if isinstance(data, dict):
        return data
    return {"consec_auth_failures": 0, "alerted": False}


def _save_auth_state(root, bot_id, state):
    atomic_write_json(_fetcher_state_path(root, bot_id), state)


def _note_auth_failure(root, bot_id, log_fn, alert_fn):
    """Ghi nhận 1 chu kỳ 401/403. Đạt 3 chu kỳ liên tiếp -> báo 1 lần
    (tới khi có lần thành công reset lại)."""
    state = _load_auth_state(root, bot_id)
    count = int(state.get("consec_auth_failures") or 0) + 1
    state["consec_auth_failures"] = count
    if count >= AUTH_FAILURE_ALERT_AFTER and not state.get("alerted"):
        state["alerted"] = True
        alert_fn(
            "fetcher_auth_failure",
            bot_id,
            {"consec_cycles": count, "hint": "token/secret lech"},
        )
    _save_auth_state(root, bot_id, state)
    log_fn("fetcher bot=%s: 401/403 chu ky lien tiep=%d" % (bot_id, count))


def _reset_auth_state(root, bot_id):
    state = _load_auth_state(root, bot_id)
    if state.get("consec_auth_failures") or state.get("alerted"):
        _save_auth_state(
            root, bot_id, {"consec_auth_failures": 0, "alerted": False}
        )


def _write_queue_file(queue_dir, bot_id, event):
    """Ghi 1 file queue tmp+rename; file đã tồn tại thì bỏ qua.
    Trả về (path, is_new). Nội dung mang bot_id + platform."""
    event_id = event.get("event_id")
    filename = "%s__%s.json" % (bot_id, ids.sanitize_filename(str(event_id)))
    path = Path(queue_dir) / filename
    if path.exists():
        return path, False
    record = event.get("record") if isinstance(event.get("record"), dict) else {}
    content = {
        "seq": event.get("seq"),
        "event_id": event_id,
        "received_at": event.get("received_at"),
        "record": record,
        "bot_id": bot_id,
        "platform": record.get("platform"),
    }
    ensure_dir(queue_dir)
    atomic_write_json(path, content)
    return path, True


def _attachment_filename(attachment):
    """Tên file an toàn để kéo qua /files: basename của đường dẫn PC,
    hoặc file_name. Không an toàn -> None (không kéo)."""
    for key in ("pc_local_path", "local_path", "file_name"):
        value = attachment.get(key)
        if isinstance(value, str) and value:
            name = value.replace("\\", "/").rstrip("/").split("/")[-1]
            if (
                name
                and not name.startswith(".")
                and name not in (".", "..")
                and _SAFE_FILENAME_RE.match(name)
            ):
                return name
    return None


def _fetch_attachments(opener, endpoint, secret, bot_id, queue_file_path,
                       content, log_fn, account_label=None):
    """Kéo file đính kèm của 1 event mới về files/<bot_id>/<event_key>/.

    Bổ sung muse_local_path vào đúng attachment trong file queue (ghi
    lại tmp+rename). Trả về số file mới kéo được. Lỗi 1 file không
    chặn file khác; Zalo (attachments rỗng) thì không làm gì.
    Request /files cũng mang header nhãn như mọi request khác.
    """
    record = content.get("record")
    if not isinstance(record, dict):
        return 0
    attachments = record.get("attachments")
    if not isinstance(attachments, list) or not attachments:
        return 0
    event_key = ids.event_key(bot_id, str(content.get("event_id")))
    # queue_file_path = <root>/queues/<bot>/<file> -> parents[2] = <root>.
    target_dir = Path(queue_file_path).parents[2] / "files" / bot_id / event_key
    downloaded = 0
    changed = False
    for attachment in attachments:
        if not isinstance(attachment, dict):
            continue
        if attachment.get("file_error"):
            continue
        filename = _attachment_filename(attachment)
        if filename is None:
            continue
        url = "%s/v1/bots/%s/files/%s" % (endpoint, bot_id, filename)
        status, body, error = _gateway_get(
            opener, url, secret, FILE_TIMEOUT_SECONDS, account_label)
        if status != 200:
            attachment["file_error"] = "download_failed"
            changed = True
            log_fn(
                "fetcher bot=%s: keo file that bai status=%s"
                % (bot_id, status)
            )
            continue
        ensure_dir(target_dir)
        dest = target_dir / filename
        if not dest.exists():
            atomic_write_bytes(dest, body)
            downloaded += 1
        attachment["muse_local_path"] = str(dest)
        changed = True
    if changed:
        atomic_write_json(queue_file_path, content)
    return downloaded


def _retry_dead_cursor_path(root, bot_id):
    return Path(root) / "retry_dead_cursors" / ("%s.json" % bot_id)


def _fetch_retry_dead(opener, root, bot_id, config, log_fn,
                     account_label):
    """Keo yeu cau gui lai thu chet 1 chu ky (NS-02, T3m — quyet
    D11 (b)): GET /v1/bots/<bot_id>/retry-dead?since=N&limit=100,
    cursor giu phia Muse (nhu center_fetcher). Tra ve so yeu cau
    da xu ly; loi mang/HTTP thi log + bo chu ky nay, khong tien
    cursor."""
    cursor_file = _retry_dead_cursor_path(root, bot_id)
    since = load_cursor(cursor_file)
    url = "%s/v1/bots/%s/retry-dead?since=%d&limit=%d" % (
        config["endpoint"], bot_id, since, QUEUE_LIMIT)
    request = urllib.request.Request(url, method="GET")
    request.add_header("Authorization", "Bearer %s" % config["secret"])
    if account_label:
        request.add_header("X-Muse-Account", account_label)
    try:
        with opener.open(request, timeout=FETCH_TIMEOUT_SECONDS) as resp:
            status = resp.status
            body = resp.read()
    except urllib.error.HTTPError as exc:
        log_fn("fetcher bot=%s: retry-dead status=%d, bo chu ky nay"
               % (bot_id, exc.code))
        return 0
    except Exception as exc:  # noqa: BLE001 - loi mang, bo chu ky nay
        log_fn("fetcher bot=%s: retry-dead loi mang class=%s, "
               "bo chu ky nay" % (bot_id, type(exc).__name__))
        return 0
    if status != 200:
        log_fn("fetcher bot=%s: retry-dead status=%d, bo chu ky nay"
               % (bot_id, status))
        return 0
    data = _parse_json_body(body)
    if not isinstance(data, dict):
        log_fn("fetcher bot=%s: retry-dead body khong phai JSON"
               % bot_id)
        return 0
    requests = data.get("requests")
    if not isinstance(requests, list):
        requests = []
    results = retry_dead.process_requests(root, bot_id, requests, log_fn)
    latest = data.get("latest_seq")
    if isinstance(latest, int) and not isinstance(latest, bool) \
            and latest >= since:
        # Chi tien cursor SAU KHI xu ly xong (nhu queue).
        save_cursor(cursor_file, latest)
    if results:
        log_fn("fetcher bot=%s: retry-dead %d yeu cau (%s)"
               % (bot_id, len(results),
                  ", ".join("%s=%s" % (r["request_id"], r["result"])
                            for r in results)))
    return len(results)


def _sync_config_and_health(opener, root, bot_id, config, log_fn,
                            account_label=None):
    """Kéo /config + /health, ghi config/<bot_id>.json +
    paused_state/<bot_id>.json (tmp+rename). Lỗi thì giữ bản cũ.
    Cả 2 request đều mang header nhãn như mọi request khác (gateway
    chỉ ghi nhận nhãn trên /queue, nhưng 1 đường code chung rẻ và
    nhất quán — doc 09 §3.1)."""
    endpoint = config["endpoint"]
    secret = config["secret"]
    status, body, _err = _gateway_get(
        opener, "%s/v1/bots/%s/config" % (endpoint, bot_id), secret,
        FETCH_TIMEOUT_SECONDS, account_label,
    )
    if status == 200:
        data = _parse_json_body(body)
        if data is not None:
            atomic_write_json(Path(root) / "config" / ("%s.json" % bot_id), data)
    status, body, _err = _gateway_get(
        opener, "%s/v1/bots/%s/health" % (endpoint, bot_id), secret,
        FETCH_TIMEOUT_SECONDS, account_label,
    )
    if status == 200:
        data = _parse_json_body(body)
        if data is not None:
            atomic_write_json(
                Path(root) / "paused_state" / ("%s.json" % bot_id),
                {
                    "bot_id": bot_id,
                    "paused": bool(data.get("paused", False)),
                    "paused_since": data.get("paused_since"),
                    "fetched_at": now_iso(),
                    "stale": bool(data.get("stale", False)),
                },
            )
    else:
        log_fn(
            "fetcher bot=%s: khong keo duoc config/health status=%s "
            "(giu ban cu)" % (bot_id, status)
        )


def _seq_sort_key(e):
    """Khoa sap event theo seq tang dan (G3 D-G3-2).

    Chi dict co seq la int (khong bool) moi lay seq; event khong phai
    dict / thieu seq / seq bool xep xuong cuoi bang 1<<62, vong lap
    duoi bo qua chung nhu cu (khong duoc raise AttributeError)."""
    if isinstance(e, dict):
        seq = e.get("seq")
        if isinstance(seq, int) and not isinstance(seq, bool):
            return seq
    return 1 << 62


def _fetch_one_bot(root, bot_id, config, log_fn, alert_fn):
    """1 chu kỳ lấy tin cho 1 bot. Trả về dict thống kê (không nội
    dung tin, không secret). Mọi lỗi đều cô lập trong bot này.

    G3: cursor chỉ tiến tới seq liên tục cao nhất đã ghi xong; event
    ghi lỗi dừng đợt (chu kỳ sau gateway gửi lại từ cursor cũ).
    Event lỗi vĩnh viễn làm cursor kẹt là fail-closed có chủ đích —
    mất 1 event còn hơn mất lặng lẽ cả đợt sau; alert
    ``fetcher_write_error`` mỗi chu kỳ là đường thoát (người vận hành
    thấy alert thì can thiệp ở gateway)."""
    stats = {
        "bot_id": bot_id,
        "events": 0,
        "new_files": 0,
        "new_attachments": 0,
        "retry_requests": 0,
        "write_errors": 0,
        "cursor_before": 0,
        "cursor_after": 0,
        "error": None,
    }
    try:
        opener = build_opener(config["endpoint"], config["via_proxy"], log_fn)
    except RuntimeError as exc:
        stats["error"] = str(exc)
        log_fn("fetcher bot=%s: %s" % (bot_id, exc))
        return stats
    cursor_file = _cursor_path(root, bot_id, config)
    queue_dir = _queue_dir(root, bot_id, config)
    cursor = load_cursor(cursor_file)
    stats["cursor_before"] = cursor
    stats["cursor_after"] = cursor
    account_label = config.get("account_id")

    since = cursor
    resynced = False
    while True:
        url = "%s/v1/bots/%s/queue?since=%d&limit=%d" % (
            config["endpoint"], bot_id, since, QUEUE_LIMIT,
        )
        status, body, error = _gateway_get(
            opener, url, config["secret"], FETCH_TIMEOUT_SECONDS,
            account_label,
        )
        if status in (401, 403):
            # Cô lập lỗi: chỉ bot này dừng, cấm tiến cursor, cấm retry.
            _note_auth_failure(root, bot_id, log_fn, alert_fn)
            stats["error"] = "auth_%d" % status
            return stats
        if status == 409:
            data = _parse_json_body(body) or {}
            floor_seq = data.get("floor_seq")
            if (
                not resynced
                and isinstance(floor_seq, int)
                and floor_seq > 0
            ):
                # D8: since = floor - 1 (read_since trả seq > since).
                gap_start = cursor + 1
                gap_end = floor_seq - 1
                log_fn(
                    "fetcher bot=%s: 409 cursor_too_old, khoang trong "
                    "da mat seq %d..%d, dong bo lai since=%d"
                    % (bot_id, gap_start, gap_end, floor_seq - 1)
                )
                alert_fn(
                    "fetcher_gap",
                    bot_id,
                    {"lost_from": gap_start, "lost_to": gap_end,
                     "floor_seq": floor_seq},
                )
                since = floor_seq - 1
                resynced = True
                _reset_auth_state(root, bot_id)
                continue
            log_fn("fetcher bot=%s: 409 lap lai, bo chu ky nay" % bot_id)
            stats["error"] = "conflict"
            return stats
        if status == 0:
            log_fn(
                "fetcher bot=%s: transport loi (%s), thu lai chu ky sau"
                % (bot_id, error)
            )
            stats["error"] = "transport"
            return stats
        if status != 200:
            log_fn("fetcher bot=%s: queue status=%s" % (bot_id, status))
            stats["error"] = "http_%d" % status
            return stats
        data = _parse_json_body(body)
        if data is None:
            log_fn("fetcher bot=%s: body queue khong phai JSON" % bot_id)
            stats["error"] = "bad_json"
            return stats
        _reset_auth_state(root, bot_id)
        if data.get("stale_cursor"):
            # Cursor vượt latest: log + báo, KHÔNG tự tiến cursor.
            log_fn(
                "fetcher bot=%s: stale_cursor (since=%d, latest_seq=%s), "
                "khong tien cursor" % (bot_id, since, data.get("latest_seq"))
            )
            alert_fn(
                "fetcher_stale_cursor",
                bot_id,
                {"since": since, "latest_seq": data.get("latest_seq")},
            )
            stats["error"] = "stale_cursor"
            return stats
        events = data.get("events")
        if not isinstance(events, list):
            events = []
        break

    stats["events"] = len(events)
    events.sort(key=_seq_sort_key)  # G3 D-G3-2: xu ly theo seq tang dan
    max_seq = cursor
    received_count = 0
    for event in events:
        if not isinstance(event, dict):
            continue
        seq = event.get("seq")
        event_id = event.get("event_id")
        if not isinstance(seq, int) or isinstance(seq, bool) or not event_id:
            log_fn("fetcher bot=%s: bo dong queue thieu seq/event_id" % bot_id)
            continue
        try:
            path, is_new = _write_queue_file(queue_dir, bot_id, event)
        except (OSError, ValueError) as exc:
            log_fn(
                "fetcher bot=%s: ghi file queue loi class=%s seq=%s event_id=%s"
                % (bot_id, type(exc).__name__, seq, event_id)
            )
            alert_fn("fetcher_write_error", bot_id,
                     {"seq": seq, "event_id": event_id,
                      "error_class": type(exc).__name__})
            stats["write_errors"] = stats.get("write_errors", 0) + 1
            break  # G3 D-G3-3: DUNG DOT, khong continue
        max_seq = max(max_seq, seq)  # chi sau khi ghi thanh cong
        if is_new:
            stats["new_files"] += 1
            received_count += 1
            content = read_json(path)
            if isinstance(content, dict):
                try:
                    stats["new_attachments"] += _fetch_attachments(
                        opener, config["endpoint"], config["secret"],
                        bot_id, path, content, log_fn, account_label,
                    )
                except Exception as exc:  # noqa: BLE001 - kéo file lỗi không chặn chu kỳ
                    log_fn(
                        "fetcher bot=%s: keo file loi class=%s"
                        % (bot_id, type(exc).__name__)
                    )
    if events:
        # Chi tien cursor toi seq lien tuc cao nhat da ghi xong; event ghi loi dung dot, chu ky sau lay lai tu cursor cu.
        save_cursor(cursor_file, max_seq)
        stats["cursor_after"] = max_seq
    if received_count and config.get("platform", "zalo") == "zalo":
        # Đếm quota CHỈ cho Zalo (02 §6); Telegram không có quota
        # tháng, traffic Telegram không được lọt vào sổ Zalo.
        accounting.increment_zalo_counter(
            root, bot_id, "received", amount=received_count
        )
        # (Bac 0 mo rong, 04/12/2026) Canh bao quota 80% (da dung
        # hoac du phong cuoi thang) 1 lan/thang qua alert_fn.
        quota_detail = accounting.claim_quota_warning_detail(
            root, bot_id)
        if quota_detail is not None:
            alert_fn("zalo_quota_warning", bot_id, quota_detail)
    _sync_config_and_health(opener, root, bot_id, config, log_fn,
                            account_label)
    # NS-02 (T3m): keo yeu cau gui lai thu chet sau khi keo queue
    # xong — loi o day khong anh huong queue/config da xong.
    try:
        stats["retry_requests"] = _fetch_retry_dead(
            opener, root, bot_id, config, log_fn, account_label)
    except Exception as exc:  # noqa: BLE001 - loi bat ngo, chi log
        log_fn("fetcher bot=%s: retry-dead loi bat ngo class=%s"
               % (bot_id, type(exc).__name__))
    log_fn(
        "fetcher bot=%s: %d events, %d file moi, %d file dinh kem, "
        "cursor %d -> %d"
        % (
            bot_id,
            stats["events"],
            stats["new_files"],
            stats["new_attachments"],
            stats["cursor_before"],
            stats["cursor_after"],
        )
    )
    return stats


@contextlib.contextmanager
def _cycle_lock(root):
    """Flock chống chạy chồng cho cả chu kỳ. Hết lượt giữ mà không
    lấy được khóa -> raise RuntimeError (caller bỏ chu kỳ)."""
    lock_path = ensure_dir(Path(root) / "locks") / "fetcher.lock"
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
    """Chạy 1 chu kỳ fetch cho mọi bot (song song). Trả về::

        {"skipped": bool, "bots": {bot_id: stats}, "errors": [...]}

    Chu kỳ trước chưa xong (flock bận) -> {"skipped": True}, không dồn.
    """
    log_fn = log_fn or _default_log
    alert_fn = alert_fn or _default_alert
    try:
        with _cycle_lock(root):
            return _run_cycle_locked(root, config_dir, log_fn, alert_fn)
    except RuntimeError:
        log_fn("fetcher: chu ky truoc chua xong, bo chu ky nay (khong don)")
        return {"skipped": True, "bots": {}, "errors": []}


def _run_cycle_locked(root, config_dir, log_fn, alert_fn):
    """Phần thân chu kỳ, chạy bên trong flock."""
    configs = load_bot_configs(root, config_dir, log_fn)
    if not configs:
        log_fn("fetcher: khong co bot nao co cau hinh")
        return {"skipped": False, "bots": {}, "errors": []}
    results = {}
    errors = []
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=len(configs)
    ) as pool:
        futures = {
            pool.submit(_fetch_one_bot, root, bot_id, config, log_fn, alert_fn): bot_id
            for bot_id, config in configs.items()
        }
        for future in concurrent.futures.as_completed(futures):
            bot_id = futures[future]
            try:
                results[bot_id] = future.result()
            except Exception as exc:  # noqa: BLE001 - cô lập lỗi từng bot
                log_fn(
                    "fetcher bot=%s: loi khong ngo class=%s"
                    % (bot_id, type(exc).__name__)
                )
                results[bot_id] = {
                    "bot_id": bot_id, "events": 0, "new_files": 0,
                    "new_attachments": 0, "cursor_before": 0,
                    "cursor_after": 0, "error": "exception",
                }
                errors.append(bot_id)
    return {"skipped": False, "bots": results, "errors": errors}


def main(argv=None):
    """CLI: python3 fetcher.py --root <thư mục gốc phía Muse>."""
    import argparse

    parser = argparse.ArgumentParser(description="Fetcher đa-bot (token-free).")
    parser.add_argument("--root", default=".",
                        help="thư mục gốc phía Muse (mặc định: .)")
    parser.add_argument("--config-dir", default=None,
                        help="thư mục fetcher-config (mặc định: <root>/fetcher-config)")
    args = parser.parse_args(argv)
    result = run_cycle(args.root, config_dir=args.config_dir)
    return 0 if not result["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

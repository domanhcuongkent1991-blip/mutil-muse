#!/usr/bin/env python3
"""Tai len / tai ve file dinh kem trung tam, phia Muse (v0.2.5, Q-C7).

Hop dong (DESIGN §4, NS-04):

- Uploader: POST /v1/center/<account_id>/files bang push secret,
  multipart, 1 file/lan, 1 request/2 giay (gioi han toc do cua
  receiver). Tra ve meta {file_id, file_name, file_size, sha256}
  hoac loi da phan loai:
    * "too_large" (413 file_too_large) — PERMANENT, khong thu lai.
    * "store_full" (413 store_full) — RETRYABLE, kho day: giu cho +
      bao chu nhan don kho (khong tu xoa file cua ai).
    * "bad_request" (400) — PERMANENT (ten file sai/mau secret/file
      rong): bao nguoi gui doi ten.
    * "auth" (401/403) — dung nhu outbox (chi dung tai khoan do).
    * "retryable" (429/5xx/loi mang) — thu lai chu ky hook sau nhu
      outbox (khong tien cursor).
  Tai len that bai han -> worker gui tin text-only kem ghi chu
  "file chua tai len duoc" (viec van bao xong bang text; file gui
  lai sau bang tin moi).
- Downloader: GET /v1/center/<account_id>/files/<file_id> qua
  gateway bang fetch secret; luu tmp trong center_files/ -> doi
  chieu sha256 -> khop moi rename thanh <file_id>; lech -> xoa tmp,
  log + bao, khong dung file lech.

Khong secret, khong noi dung file trong log. Chi stdlib.

Luu y ve gioi han toc do: receiver chan 1 request/2s/tai khoan —
uploader chi goi 1 lan/file; gap 429 thi tra "retryable" de chu ky
hook sau thu lai, khong tu choi doi trong tien trinh.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.request
from pathlib import Path

import muse_common  # noqa: F401  (dua repo root len sys.path)
import center_fetcher
import fetcher
from muse_common import ensure_dir
from shared import ids

MAX_FILE_BYTES = 50 * 1024 * 1024  # 50 MB/file — DOI 20/11 (sua Q-C7 cu 19/11)
UPLOAD_TIMEOUT_SECONDS = 180  # file 50 MB qua Tailscale can timeout dai — tang tu 60s (file 10 MB)
DOWNLOAD_TIMEOUT_SECONDS = 180  # tai file 50 MB qua Tailscale — tang tu 60s nhu upload
FILES_DIRNAME = "center_files"
FILE_ID_RE = re.compile(r"^f-[0-9a-f]{12}$")


def _default_log(message):
    print(message, flush=True)


def _default_alert(kind, account_id, detail):
    print("ALERT kind=%s account=%s detail=%s"
          % (kind, account_id, detail), flush=True)


def build_multipart(file_name, data):
    """Dung body multipart/form-data cho 1 file (truong "file").
    Tra ve (body_bytes, content_type)."""
    boundary = "----centerfile" + secrets.token_hex(12)
    head = (
        "--%s\r\n"
        'Content-Disposition: form-data; name="file"; filename="%s"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ) % (boundary, file_name.replace('"', ""))
    body = head.encode("utf-8") + bytes(data) + (
        "\r\n--%s--\r\n" % boundary).encode("utf-8")
    return body, "multipart/form-data; boundary=%s" % boundary


def classify_upload_status(status, body):
    """Phan loai loi tai len thanh (kind, permanent).

    kind: "ok" | "too_large" | "store_full" | "bad_request" |
    "auth" | "retryable". ``permanent`` True = khong thu lai.
    """
    if status == 200:
        return "ok", False
    if status in (401, 403):
        return "auth", True
    if status == 429 or status >= 500 or status == 0:
        return "retryable", False
    if status == 413:
        error = body.get("error") if isinstance(body, dict) else None
        if error == "store_full":
            return "store_full", False
        return "too_large", True
    return "bad_request", True


def _http_post_multipart(opener, url, secret, body, content_type,
                         timeout, account_label=None):
    """POST multipart, tra ve (status, body_dict_or_None, error_text).
    status=0 nghia la loi transport. Khong bao gio dua secret hay
    noi dung file vao thong bao loi."""
    headers = {
        "Authorization": "Bearer " + secret,
        "Content-Type": content_type,
    }
    label = fetcher._valid_account_label(account_label)
    if label is not None:
        headers["X-Muse-Account"] = label
    request = urllib.request.Request(
        url, data=body, headers=headers, method="POST")
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read()
        except Exception:  # noqa: BLE001 - body doc loi thi coi nhu rong
            raw = b""
        status = exc.code
    except Exception as exc:  # noqa: BLE001 - moi loi transport ve 1 kenh
        return 0, None, "%s: %s" % (type(exc).__name__, exc)
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        parsed = None
    return status, parsed if isinstance(parsed, dict) else None, None


def _load_config(root, account_id, log_fn):
    """Config trung tam cua 1 tai khoan (center-config/<id>.json).
    Thieu -> (None, ly do)."""
    ids.validate_bot_id(account_id)
    configs = center_fetcher.load_center_configs(root, log_fn=log_fn)
    config = configs.get(account_id)
    if config is None:
        return None, "no_config"
    return config, None


def upload_file(root, account_id, file_path, config=None, log_fn=None,
                http_post_fn=None):
    """Tai 1 file len hub. Tra ve (meta, None) khi xong, hoac
    (None, {"kind": ..., "permanent": bool, "detail": ...}) khi loi.

    ``file_path``: duong dan file cuc bo (ten file goc lay tu ten
    file nay). Kiem tra cuc bo truoc khi goi mang: rong -> bad_request;
    qua 50 MB -> too_large (khong goi mang).
    """
    log_fn = log_fn or _default_log
    if config is None:
        config, error = _load_config(root, account_id, log_fn)
        if config is None:
            return None, {"kind": "auth", "permanent": True,
                          "detail": error}
    if not config.get("receiver_endpoint") or not config.get("push_secret"):
        return None, {"kind": "auth", "permanent": True,
                      "detail": "no_receiver_config"}
    try:
        path = Path(file_path)
        data = path.read_bytes()
    except OSError as exc:
        return None, {"kind": "bad_request", "permanent": True,
                      "detail": "khong doc duoc file: %s"
                      % type(exc).__name__}
    file_name = path.name
    if not data:
        return None, {"kind": "bad_request", "permanent": True,
                      "detail": "empty_file"}
    if len(data) > MAX_FILE_BYTES:
        return None, {"kind": "too_large", "permanent": True,
                      "detail": "file_too_large"}
    body, content_type = build_multipart(file_name, data)
    url = "%s/v1/center/%s/files" % (
        config["receiver_endpoint"], account_id)
    if http_post_fn is not None:
        status, parsed, error = http_post_fn(
            url, config["push_secret"], body, content_type,
            UPLOAD_TIMEOUT_SECONDS, config.get("account_id"))
    else:
        try:
            opener = fetcher.build_opener(
                config["receiver_endpoint"], config.get("via_proxy", False),
                log_fn)
        except RuntimeError as exc:
            return None, {"kind": "retryable", "permanent": False,
                          "detail": str(exc)}
        status, parsed, error = _http_post_multipart(
            opener, url, config["push_secret"], body, content_type,
            UPLOAD_TIMEOUT_SECONDS, config.get("account_id"))
    if status == 0:
        log_fn("center_files account=%s: tai len loi transport (%s)"
               % (account_id, error))
        return None, {"kind": "retryable", "permanent": False,
                      "detail": error}
    kind, permanent = classify_upload_status(status, parsed)
    if kind != "ok":
        log_fn("center_files account=%s: tai len status=%s kind=%s"
               % (account_id, status, kind))
        return None, {"kind": kind, "permanent": permanent,
                      "detail": (parsed or {}).get("error")}
    meta = {"file_id": parsed.get("file_id"),
            "file_name": parsed.get("file_name"),
            "file_size": parsed.get("file_size"),
            "sha256": parsed.get("sha256")}
    log_fn("center_files account=%s: da tai len file_id=%s size=%s"
           % (account_id, meta["file_id"], meta["file_size"]))
    return meta, None


def download_file(root, account_id, file_id, expected_sha256,
                  config=None, log_fn=None, alert_fn=None):
    """Tai 1 file ve tu gateway. Tra ve (duong dan file, None) khi
    xong, hoac (None, {"kind": ..., "detail": ...}) khi loi.

    Luu tmp trong center_files/ -> doi chieu sha256 -> khop moi
    rename thanh <file_id> (600). Lech -> xoa tmp, log + bao, khong
    dung file lech. File da co san + khop sha256 thi dung lai.
    """
    log_fn = log_fn or _default_log
    alert_fn = alert_fn or _default_alert
    if not isinstance(file_id, str) or not FILE_ID_RE.match(file_id):
        return None, {"kind": "bad_request",
                      "detail": "file_id sai mau"}
    if config is None:
        config, error = _load_config(root, account_id, log_fn)
        if config is None:
            return None, {"kind": "auth", "detail": error}
    if not config.get("endpoint") or not config.get("fetch_secret"):
        return None, {"kind": "auth", "detail": "no_fetch_config"}
    files_dir = ensure_dir(Path(root) / FILES_DIRNAME)
    target = files_dir / file_id
    if target.exists():
        try:
            existing = target.read_bytes()
        except OSError:
            existing = None
        if existing is not None and hashlib.sha256(existing).hexdigest() \
                == expected_sha256:
            return target, None
    url = "%s/v1/center/%s/files/%s" % (
        config["endpoint"], account_id, file_id)
    try:
        opener = fetcher.build_opener(
            config["endpoint"], config.get("via_proxy", False), log_fn)
    except RuntimeError as exc:
        return None, {"kind": "retryable", "detail": str(exc)}
    status, data, error = fetcher._gateway_get(
        opener, url, config["fetch_secret"], DOWNLOAD_TIMEOUT_SECONDS,
        config.get("account_id"))
    if status == 0:
        log_fn("center_files account=%s: tai ve loi transport (%s)"
               % (account_id, error))
        return None, {"kind": "retryable", "detail": error}
    if status == 404:
        return None, {"kind": "not_found",
                      "detail": "file khong ton tai tren hub"}
    if status in (401, 403):
        return None, {"kind": "auth",
                      "detail": "http_%d" % status}
    if status != 200:
        return None, {"kind": "retryable",
                      "detail": "http_%d" % status}
    sha256 = hashlib.sha256(data).hexdigest()
    if sha256 != expected_sha256:
        alert_fn("center_file_sha_mismatch", account_id,
                 "file_id=%s" % file_id)
        log_fn("center_files account=%s: file_id=%s lech sha256, "
               "khong dung file" % (account_id, file_id))
        return None, {"kind": "sha_mismatch",
                      "detail": "sha256 khong khop"}
    tmp_path = files_dir / (file_id + ".tmp")
    try:
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                     0o600)
        try:
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp_path, target)
    except OSError as exc:
        return None, {"kind": "io_error",
                      "detail": "%s: %s" % (type(exc).__name__, exc)}
    return target, None


def main(argv=None):
    """CLI: python3 center_files.py --root <root> --account-id <id>
    upload <duong dan file> | download <file_id> <sha256>.

    - upload: in meta JSON (file_id/file_name/file_size/sha256) khi
      xong; loi thi in kind + detail ra stderr, exit 1.
    - download: in duong dan file da luu khi xong.
    """
    import argparse

    parser = argparse.ArgumentParser(
        description="Center files phia Muse: tai len / tai ve file "
                    "dinh kem (T3b).")
    parser.add_argument("--root", default=".",
                        help="thu muc goc phia Muse (mac dinh: .)")
    parser.add_argument("--account-id", default=None,
                        help="tai khoan trung tam")
    parser.add_argument("command", choices=["upload", "download"],
                        help="lenh")
    parser.add_argument("arg1", help="upload: duong dan file; "
                        "download: file_id")
    parser.add_argument("arg2", default=None, nargs="?",
                        help="download: sha256 ky vong")
    args = parser.parse_args(argv)
    if args.account_id is None:
        print("center_files: --account-id la bat buoc", file=sys.stderr)
        return 2
    if args.command == "upload":
        meta, error = upload_file(args.root, args.account_id, args.arg1)
        if error is not None:
            print("center_files upload: %s (%s)"
                  % (error["kind"], error.get("detail")),
                  file=sys.stderr)
            return 1
        print(json.dumps(meta, ensure_ascii=False))
        return 0
    if args.arg2 is None:
        print("center_files download: can sha256 ky vong",
              file=sys.stderr)
        return 2
    path, error = download_file(args.root, args.account_id, args.arg1,
                                args.arg2)
    if error is not None:
        print("center_files download: %s (%s)"
              % (error["kind"], error.get("detail")), file=sys.stderr)
        return 1
    print(str(path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

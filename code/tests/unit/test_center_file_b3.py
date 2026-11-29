#!/usr/bin/env python3
"""Test B3 (v0.6.0): dau-cuoi gui file kind ``hoi`` qua 2 phong.

Duong gui file da co tu T3b; phan CON THIEU ma file nay bu dap:
tin ``hoi`` kem file qua outbox -> hub ghi record co ``file`` ->
UI hien chip "Tep dinh kem" + link tai ve -> tai ve khop sha256,
cho CA phong rieng (``dm:muse-phu``) LAN khung chung — theo F1
(gui file ca 2 loai phong). Kiem ca chieu nguoc: file phong rieng
KHONG lot sang khung chung.

KHONG viet trung phan da co o tests/unit/test_center_t3b.py:
- upload (ok/auth/400/413 qua 50 MB/store-full/dung 50 MB),
  test_upload_ok_and_message_with_file, test_upload_too_large_413,
  test_save_file_too_large, test_save_file_exactly_50mb_ok;
- outbox --file-id / enqueue_message(file_id=...),
  test_cli_file_id_message_and_report_done,
  test_enqueue_message_file_rules, test_post_row_includes_file_id;
- store ghi record.file, test_append_message_with_file_schema_v2;
- file_id khong ton tai -> 400 unknown_file_id,
  test_message_unknown_file_id_two_cases,
  test_append_message_file_errors;
- giao-viec kem file -> 400 kind_not_allowed,
  test_message_giao_viec_with_file_rejected;
- UI gui file qua form + tai ve, test_send_message_with_file_ok,
  test_send_file_only_no_body_ok, test_send_file_too_large_rejected,
  test_download_file_ok_and_404;
- dau-cuoi dang bao-cao (khong chip UI),
  test_end_to_end_upload_outbox_fetch_download.

unittest, stdlib-only, HTTP that tren localhost (gateway + receiver
that trong tien trinh) + UiApp that truc tiep tren cung pc_root.
Moi secret deu la mau gia "TEST-FAKE-...", khong secret that.
"""

import hashlib
import re
import unittest
from urllib.parse import urlencode

# Import test_center_t3b TRUOC: module nay chen muse-side + repo
# root vao sys.path (can cho center_* ben duoi).
from tests.unit.test_center_t3b import (  # noqa: E402
    FETCH_PHU,
    PASSWORD,
    T3bMuseFixture,
    _http_json,
)

import center_fetcher  # noqa: E402
import center_files  # noqa: E402
import center_outbox  # noqa: E402
from pc.ui import ui_app, ui_auth  # noqa: E402


class TestHoiFileEndToEnd(T3bMuseFixture):
    """Upload -> outbox hoi kem file -> hub -> feed -> UI chip ->
    tai ve khop sha256, cho 1 phong (dm hoac chung)."""

    def setUp(self):
        super().setUp()
        # UiApp that tren CUNG pc_root voi gateway/receiver (de doc
        # record hub vua ghi) — mat khau nhu T3bUiFixture.
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.pc_root / "ui-config" / "password.hash").write_text(
            hashed + "\n", encoding="utf-8")
        self.ui = ui_app.UiApp(
            self.pc_root,
            unit_runner=lambda a, b: (0, ""),
            unit_status_fn=lambda bot_id: "active",
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: ["log ok"],
            verify_fn=lambda p, u, t: (True, {"id": "1", "name": "Bot"}),
            gateway_status_fn=lambda: "active")

    # -- helpers UI (theo mau T3bUiFixture) ---------------------------
    def _ui_request(self, method, path, form=None, headers=None,
                    query=None, raw_body=None):
        body = raw_body if raw_body is not None else b""
        hdrs = dict(headers or {})
        if form is not None:
            body = urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        return ui_app.Request(method, path, query=query or {},
                              headers=hdrs, body=body,
                              client_ip="127.0.0.1")

    def _ui_login(self):
        resp = self.ui.handle(self._ui_request("GET", "/login"))
        csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
                         resp.body).group(1).decode()
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.ui.handle(self._ui_request(
            "POST", "/login",
            form={"password": PASSWORD, "login_csrf": csrf},
            headers={"Cookie": cookie}))
        self.assertEqual(resp.status, 302, resp.body[:200])
        return resp.headers["Set-Cookie"].split(";")[0]

    def _ui_get_chat(self, session_cookie, room):
        resp = self.ui.handle(self._ui_request(
            "GET", "/", headers={"Cookie": session_cookie},
            query={"tab": ["chat"], "room": [room]}))
        self.assertEqual(resp.status, 200, resp.body[:200])
        return resp.body.decode()

    # -- chuoi dau-cuoi chung cho 1 phong ----------------------------
    def _run_chain(self, room, file_name, body_text):
        data = ("noi dung file B3 phong %s\n" % room).encode("utf-8")
        path = self._local_file(file_name, data)
        # 1. Upload file len hub.
        meta, error = center_files.upload_file(
            self.muse_root, "muse-phu", path)
        self.assertIsNone(error, error)
        self.assertEqual(meta["sha256"],
                         hashlib.sha256(data).hexdigest())
        # 2. Tin hoi kem file_id qua outbox (room cua phong do).
        row = center_outbox.enqueue_message(
            self.muse_root, "muse-phu", "hoi", body_text,
            file_id=meta["file_id"], room=room)
        self.assertEqual(row["file_id"], meta["file_id"])
        self.assertEqual(row["room"], room)
        result = center_outbox.flush(self.muse_root,
                                     account_id="muse-phu")
        self.assertEqual(result["sent"], 1, result)
        # 3. Fetcher keo feed: record co kind hoi + room + file.
        fetched = center_fetcher.run_cycle(
            self.muse_root, log_fn=lambda msg: None,
            alert_fn=lambda k, a, d: None)
        self.assertFalse(fetched["skipped"])
        messages, _ = center_fetcher.read_jsonl(
            self.muse_root / "center_messages.jsonl")
        self.assertEqual(len(messages), 1)
        record = messages[0]["record"]
        self.assertEqual(record["kind"], "hoi")
        self.assertEqual(record["room"], room)
        self.assertEqual(record["file"]["file_id"], meta["file_id"])
        self.assertEqual(record["file"]["sha256"], meta["sha256"])
        self.assertEqual(record["file"]["file_name"], file_name)
        # 3b. Feed qua gateway: cung record, khong base64.
        status, feed, _ = _http_json(
            self.gw_port, "GET",
            "/v1/center/muse-phu/feed?since=0", secret=FETCH_PHU)
        self.assertEqual(status, 200)
        fed = [e for e in feed["events"]
               if e.get("kind") == "message"]
        self.assertEqual(len(fed), 1)
        self.assertEqual(fed[0]["record"]["file"]["file_id"],
                         meta["file_id"])
        # 4. UI: chip "Tep dinh kem" + link tai ve trong phong do.
        session_cookie = self._ui_login()
        html = self._ui_get_chat(session_cookie, room)
        self.assertIn(body_text, html)
        self.assertIn("Tệp đính kèm", html)
        self.assertIn(file_name, html)
        self.assertIn("/center/files/%s" % meta["file_id"], html)
        self.assertNotIn("<img", html)
        # 4b. Phong kia KHONG thay file nay (cach ly phong).
        other = "chung" if room != "chung" else "dm:muse-phu"
        html_other = self._ui_get_chat(session_cookie, other)
        self.assertNotIn(file_name, html_other)
        self.assertNotIn("/center/files/%s" % meta["file_id"],
                         html_other)
        # 5. Tai ve qua gateway, bytes khop sha256 goc.
        target, error = center_files.download_file(
            self.muse_root, "muse-phu", meta["file_id"], meta["sha256"])
        self.assertIsNone(error, error)
        self.assertEqual(target.read_bytes(), data)
        return meta

    def test_hoi_file_dm_end_to_end(self):
        self._run_chain("dm:muse-phu", "ket-qua-rieng.pdf",
                        "Hoi kem file phong rieng")

    def test_hoi_file_chung_end_to_end(self):
        self._run_chain("chung", "ket-qua-chung.pdf",
                        "Hoi kem file khung chung")


if __name__ == "__main__":
    unittest.main()

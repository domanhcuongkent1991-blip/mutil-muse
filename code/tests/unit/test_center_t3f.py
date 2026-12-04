#!/usr/bin/env python3
"""Test chặng T3f (v0.5.0): trang Cài đặt chung + dọn dẹp tự động.

Chạy bằng: python3 -m unittest tests.unit.test_center_t3f
Chuẩn: unittest, stdlib-only, không socket, không secret thật.

Bao phủ 10 tiêu chí PLAN T3f: trang /settings 6 nhóm; đổi cài đặt
+ audit 1 dòng/khóa; lệnh prune; hẹn giờ + chạy bù; tự dọn khi kho
gần đầy (kèm test không treo — NS-01); nút "Dọn ngay"; tương thích
file center.json cũ; kiểm 360px bằng test; nhóm File hiển thị +
cảnh báo 80%; cổng chặn T3f -> T3g (ghi chú ở cuối file).
"""

import json
import re
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

from pc.center import center_store, prune_runner
from pc.ui import ui_app, ui_auth, ui_pages, ui_store
from pc.ui.ui_static import APP_CSS

PASSWORD = "mat-khau-thu-t3f"  # mat khau GIA chi dung trong test


def _iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(epoch))


def _old_iso(days):
    return (datetime.now(timezone.utc)
            - timedelta(days=days)).isoformat()


class TestCenterConfig(unittest.TestCase):
    """Tiêu chí 7: center.json cũ tương thích; khóa mới về mặc định."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "ui-config").mkdir()

    def _write_config(self, data):
        (self.root / "ui-config" / "center.json").write_text(
            json.dumps(data), encoding="utf-8")

    def test_defaults_when_file_missing(self):
        config = center_store.load_center_config(self.root)
        self.assertEqual(config["prune_day"], "sun")
        self.assertEqual(config["prune_retention_days"], 30)
        self.assertEqual(config["prune_near_full_fraction"], 0.8)
        self.assertEqual(config["overdue_severe_hours"], 24)

    def test_old_file_only_created_at_and_overdue(self):
        self._write_config({"version": 1, "created_at": "2026-11-19",
                            "overdue_severe_hours": 48})
        config = center_store.load_center_config(self.root)
        self.assertEqual(config["overdue_severe_hours"], 48)
        self.assertEqual(config["prune_day"], "sun")
        self.assertEqual(config["prune_retention_days"], 30)
        self.assertEqual(config["prune_near_full_fraction"], 0.8)

    def test_out_of_range_falls_back_to_default_no_crash(self):
        self._write_config({"prune_day": "ngay-mai",
                            "prune_retention_days": 45,
                            "prune_near_full_fraction": 1.5,
                            "overdue_severe_hours": 0})
        config = center_store.load_center_config(self.root)
        self.assertEqual(config["prune_day"], "sun")
        self.assertEqual(config["prune_retention_days"], 30)
        self.assertEqual(config["prune_near_full_fraction"], 0.8)
        self.assertEqual(config["overdue_severe_hours"], 24)

    def test_validate_rejects_unknown_key_and_bad_values(self):
        clean, error = center_store.validate_center_config_updates(
            {"prune_day": "mon", "khoa-la": 1})
        self.assertIsNone(clean)
        self.assertIn("không hợp lệ", error)
        for bad in ({"prune_day": "xyz"},
                    {"prune_retention_days": 45},
                    {"prune_retention_days": "30"},
                    {"prune_near_full_fraction": 0.4},
                    {"prune_near_full_fraction": 1.0},
                    {"overdue_severe_hours": 0},
                    {"overdue_severe_hours": 169}):
            clean, error = center_store.validate_center_config_updates(bad)
            self.assertIsNone(clean, bad)
            self.assertIsNotNone(error, bad)
        clean, error = center_store.validate_center_config_updates(
            {"prune_day": "fri", "prune_retention_days": 7,
             "prune_near_full_fraction": 0.5,
             "overdue_severe_hours": 168})
        self.assertIsNone(error)
        self.assertEqual(clean["prune_near_full_fraction"], 0.5)

    def test_save_round_trip_keeps_unknown_keys_and_mode_600(self):
        self._write_config({"version": 1, "khoa-cu-la": "giu-lai",
                            "overdue_severe_hours": 24})
        config = center_store.save_center_config(
            self.root, {"prune_day": "sat", "prune_retention_days": 60})
        self.assertEqual(config["prune_day"], "sat")
        self.assertEqual(config["prune_retention_days"], 60)
        raw = json.loads((self.root / "ui-config"
                          / "center.json").read_text(encoding="utf-8"))
        # Khoa la DA CO trong file duoc giu nguyen (GC-02).
        self.assertEqual(raw.get("khoa-cu-la"), "giu-lai")
        self.assertEqual((self.root / "ui-config" / "center.json")
                         .stat().st_mode & 0o777, 0o600)

    def test_read_prune_state_none_when_missing(self):
        self.assertIsNone(center_store.read_prune_state(self.root))


class TestPruneAll(unittest.TestCase):
    """Tiêu chí 3: lệnh prune dọn đúng (sự kiện + file, 1 lần giữ
    khóa, ghi prune_state.json)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = center_store.CenterStore(self.root)
        self.now = datetime.now(timezone.utc)

    def _write_events(self, rows):
        path = self.root / "data" / "center" / "events.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n"
                                for row in rows), encoding="utf-8")
        (self.root / "data" / "center" / "seq.json").write_text(
            json.dumps({"center_seq": len(rows), "floor_seq": 0}),
            encoding="utf-8")

    def _age_file_meta(self, file_id, days):
        meta_path = (self.root / "data" / "center" / "files"
                     / (file_id + ".meta.json"))
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["uploaded_at"] = _old_iso(days)
        meta_path.write_text(json.dumps(meta), encoding="utf-8")

    def test_prune_all_cuts_old_events_and_their_files(self):
        # Gắn file vào tin cũ rồi giả tuổi tin + file về 40 ngày trước.
        meta = self.store.save_file("owner", "cu.pdf", b"du-lieu-cu")
        self.store.append_message("owner", "hoi", None, None, "tin cu",
                                  "m-aaaaaaaaaa01",
                                  file_id=meta["file_id"])
        rows = self.store.read_events()
        for row in rows:
            row["at"] = _old_iso(40)
        self._write_events(rows)
        self._age_file_meta(meta["file_id"], 40)
        stats = self.store.prune_all(trigger="manual", now=self.now)
        self.assertEqual(stats["trigger"], "manual")
        self.assertEqual(stats["events_pruned"], 1)
        self.assertEqual(stats["files_deleted"], 1)
        self.assertFalse((self.root / "data" / "center" / "files"
                          / meta["file_id"]).exists())
        state = center_store.read_prune_state(self.root)
        self.assertEqual(state["last_prune_trigger"], "manual")
        self.assertEqual(state["last_prune_result"]["events_pruned"], 1)
        self.assertEqual((self.root / "data" / "center"
                          / "prune_state.json").stat().st_mode & 0o777,
                         0o600)

    def test_prune_all_keeps_referenced_file_and_deletes_unreferenced(self):
        # File có tin tham chiếu (mới) thì giữ; file không tham chiếu
        # mà quá 7 ngày thì xóa.
        fresh = self.store.save_file("owner", "moi.pdf", b"moi")
        old = self.store.save_file("owner", "cu.pdf", b"cu")
        self._age_file_meta(old["file_id"], 10)
        self.store.append_message("owner", "hoi", None, None, "tin moi",
                                  "m-aaaaaaaaaa02",
                                  file_id=fresh["file_id"])
        stats = self.store.prune_all(trigger="manual", now=self.now)
        self.assertEqual(stats["files_deleted"], 1)
        self.assertTrue((self.root / "data" / "center" / "files"
                         / fresh["file_id"]).exists())
        self.assertFalse((self.root / "data" / "center" / "files"
                          / old["file_id"]).exists())

    def test_prune_all_uses_retention_from_config(self):
        self.store.append_message("owner", "hoi", None, None,
                                  "tin 10 ngay", "m-aaaaaaaaaa03")
        rows = self.store.read_events()
        for row in rows:
            row["at"] = _old_iso(10)
        self._write_events(rows)
        (self.root / "ui-config").mkdir(exist_ok=True)
        (self.root / "ui-config" / "center.json").write_text(
            json.dumps({"prune_retention_days": 7}), encoding="utf-8")
        stats = self.store.prune_all(trigger="manual", now=self.now)
        self.assertEqual(stats["events_pruned"], 1)


class TestPruneRunner(unittest.TestCase):
    """Tiêu chí 4: lệnh bọc — đúng ngày dọn / dọn bù lỡ kỳ / bỏ qua."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "ui-config").mkdir()
        (self.root / "ui-config" / "center.json").write_text(
            json.dumps({"prune_day": "sun", "prune_retention_days": 30,
                        "prune_near_full_fraction": 0.8,
                        "overdue_severe_hours": 24}), encoding="utf-8")
        self.tz = timezone.utc

    def _config(self):
        return center_store.load_center_config(self.root)

    def test_today_is_prune_day_runs(self):
        # 22/11/2026 là Chủ nhật.
        now = datetime(2026, 11, 22, 21, 0, tzinfo=self.tz)
        run, reason = prune_runner.decide_prune(self._config(), None, now)
        self.assertTrue(run)
        self.assertEqual(reason, "today_is_prune_day")

    def test_missed_prune_day_runs_catch_up_on_non_prune_day(self):
        # Thứ Hai 23/11, chưa dọn lần nào -> dọn bù.
        now = datetime(2026, 11, 23, 21, 0, tzinfo=self.tz)
        run, reason = prune_runner.decide_prune(self._config(), None, now)
        self.assertTrue(run)
        self.assertEqual(reason, "missed_prune_day")

    def test_already_pruned_this_cycle_skips(self):
        state = {"last_prune_at": "2026-11-22T21:00:00+00:00",
                 "last_prune_trigger": "schedule",
                 "last_prune_result": {}}
        for day in (23, 24, 25, 26, 27, 28):  # T2..T7 sau CN 22/11
            now = datetime(2026, 11, day, 21, 0, tzinfo=self.tz)
            run, reason = prune_runner.decide_prune(
                self._config(), state, now)
            self.assertFalse(run, day)
            self.assertEqual(reason, "not_prune_day")

    def test_gc01_changing_prune_day_may_cause_one_extra_catch_up(self):
        # Dọn CN 22/11 xong; thứ Bảy 28/11 đổi ngày thành thứ Sáu ->
        # thứ Bảy 21:00 thấy kỳ thứ Sáu (27/11) đã qua mà last_prune
        # còn trước đó -> dọn bù 1 lần (vô hại, không phải lỗi).
        (self.root / "ui-config" / "center.json").write_text(
            json.dumps({"prune_day": "fri"}), encoding="utf-8")
        state = {"last_prune_at": "2026-11-22T21:00:00+00:00",
                 "last_prune_trigger": "schedule",
                 "last_prune_result": {}}
        now = datetime(2026, 11, 28, 21, 0, tzinfo=self.tz)
        run, reason = prune_runner.decide_prune(
            self._config(), state, now)
        self.assertTrue(run)
        self.assertEqual(reason, "missed_prune_day")

    def test_run_writes_schedule_state_and_cli_json(self):
        now = datetime(2026, 11, 22, 21, 0, tzinfo=self.tz)
        result = prune_runner.run(self.root, now=now)
        self.assertTrue(result["ran"])
        self.assertEqual(result["result"]["trigger"], "schedule")
        state = center_store.read_prune_state(self.root)
        self.assertEqual(state["last_prune_trigger"], "schedule")
        # CLI: --now ISO, in JSON, thoát 0.
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = prune_runner.main(
                ["--root", str(self.root),
                 "--now", "2026-11-23T21:00:00+00:00"])
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(buf.getvalue())["ran"])


class TestNearFullUpload(unittest.TestCase):
    """Tiêu chí 5: tự dọn khi kho gần đầy — đúng quy tắc 413 (CHẶN-1
    đã sửa) + không treo (NS-01)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = center_store.CenterStore(self.root)
        self.now = datetime.now(timezone.utc)

    def _age_file_meta(self, file_id, days):
        meta_path = (self.root / "data" / "center" / "files"
                     / (file_id + ".meta.json"))
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["uploaded_at"] = _old_iso(days)
        meta_path.write_text(json.dumps(meta), encoding="utf-8")

    def test_upload_prunes_old_unreferenced_first_so_new_file_fits(self):
        with mock.patch.object(center_store, "MAX_FILE_STORE_BYTES",
                               1000):
            old = self.store.save_file("owner", "cu.bin", b"x" * 800)
            self._age_file_meta(old["file_id"], 10)
            # Kho 800/1000 = 80% -> lần tải sau tự dọn trước: file cũ
            # (không tham chiếu, quá 7 ngày) bị xóa nên file 300 byte
            # vừa chỗ (800 đã xóa + 300 <= 1000).
            meta = self.store.save_file("owner", "moi.bin", b"y" * 300)
            self.assertEqual(meta["file_size"], 300)
            self.assertFalse((self.root / "data" / "center" / "files"
                              / old["file_id"]).exists())
            state = center_store.read_prune_state(self.root)
            self.assertEqual(state["last_prune_trigger"], "near_full")

    def test_upload_all_referenced_still_413_after_prune(self):
        with mock.patch.object(center_store, "MAX_FILE_STORE_BYTES",
                               1000):
            big = self.store.save_file("owner", "lon.bin", b"x" * 850)
            # Gắn file vào tin mới -> đang dùng, không dọn được.
            self.store.append_message("owner", "hoi", None, None, "tin",
                                      "m-aaaaaaaaaa05",
                                      file_id=big["file_id"])
            with self.assertRaises(center_store.CenterError) as cm:
                self.store.save_file("owner", "them.bin", b"z" * 200)
            self.assertEqual(
                (cm.exception.http_status, cm.exception.error),
                (413, "store_full"))
            self.assertTrue((self.root / "data" / "center" / "files"
                             / big["file_id"]).exists())

    def test_upload_allowed_when_after_prune_total_under_2gb_despite_80pct(self):
        # Quy tắc 413 chỉ theo dung lượng: kho sau dọn còn dưới giới
        # hạn thì cho tải lên dù vẫn >= 80% (vd 1,7 GB + 10 MB).
        with mock.patch.object(center_store, "MAX_FILE_STORE_BYTES",
                               1000):
            self.store.save_file("owner", "a.bin", b"x" * 850)
            meta = self.store.save_file("owner", "b.bin", b"y" * 100)
            self.assertEqual(meta["file_size"], 100)
            self.assertEqual(self.store.store_total_bytes(), 950)

    def test_upload_at_near_full_does_not_hang_with_timeout(self):
        # NS-01: save_file CẤM gọi thẳng prune()/prune_files() public
        # (treo vĩnh viễn do flock lấy lần 2). Chặn bằng mock: nếu
        # code gọi nhầm hàm public thì raise ngay; đồng thời chạy
        # trong thread kèm timeout để treo thật cũng không kẹt suite.
        with mock.patch.object(center_store, "MAX_FILE_STORE_BYTES",
                               1000):
            self.store.save_file("owner", "a.bin", b"x" * 850)
            errors = []

            def _run():
                try:
                    with mock.patch.object(
                            center_store.CenterStore, "prune",
                            side_effect=AssertionError(
                                "goi nham prune() public")):
                        with mock.patch.object(
                                center_store.CenterStore, "prune_files",
                                side_effect=AssertionError(
                                    "goi nham prune_files() public")):
                            self.store.save_file(
                                "owner", "b.bin", b"y" * 100)
                except Exception as exc:  # noqa: BLE001 — ghi lại
                    errors.append(exc)

            thread = threading.Thread(target=_run, daemon=True)
            thread.start()
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive(),
                             "save_file treo khi kho >= 80% (deadlock?)")
            self.assertEqual(errors, [])

    def test_prune_state_trigger_near_full_recorded(self):
        with mock.patch.object(center_store, "MAX_FILE_STORE_BYTES",
                               1000):
            self.store.save_file("owner", "a.bin", b"x" * 850)
            self.store.save_file("owner", "b.bin", b"y" * 10)
            state = center_store.read_prune_state(self.root)
            self.assertEqual(state["last_prune_trigger"], "near_full")


class SettingsUiFixture(unittest.TestCase):
    """Fixture UI tối thiểu (theo mẫu test_ui_center_t3)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "secrets").mkdir()
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "ui-config").mkdir()
        self.now = time.time()
        (self.root / "registry.json").write_text(
            json.dumps({"version": 1, "bots": {
                "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                          "display_name": "Bot A", "enabled": True,
                          "paused": False, "awaiting_muse_sync": False,
                          "token_pending_verification": False}}}),
            encoding="utf-8")
        (self.root / "ui-config" / "accounts.json").write_text(
            json.dumps({"version": 1, "accounts": {
                "muse-chinh": {"display_name": "Muse chính",
                               "center_participating": True}}}),
            encoding="utf-8")
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.root / "ui-config" / "password.hash").write_text(
            hashed + "\n", encoding="utf-8")
        self.app = ui_app.UiApp(
            self.root,
            unit_runner=lambda a, b: (0, ""),
            unit_status_fn=lambda bot_id: "active",
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: ["log ok"],
            verify_fn=lambda p, u, t: (True, {"id": "1", "name": "Bot"}),
            gateway_status_fn=lambda: "active")
        self.store = center_store.CenterStore(self.root)

    def request(self, method, path, form=None, headers=None, query=None,
                client_ip="127.0.0.1"):
        body = b""
        hdrs = dict(headers or {})
        if form is not None:
            body = urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        return ui_app.Request(method, path, query=query or {}, headers=hdrs,
                              body=body, client_ip=client_ip)

    def login(self, password=None):
        password = password or PASSWORD
        resp = self.app.handle(self.request("GET", "/login"))
        csrf = re.search(rb'name="login_csrf" value="([^\"]+)"',
                         resp.body).group(1).decode()
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login",
            form={"password": password, "login_csrf": csrf},
            headers={"Cookie": cookie}))
        self.assertEqual(resp.status, 302, resp.body[:200])
        session_cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "GET", "/", headers={"Cookie": session_cookie}))
        csrf_token = re.search(
            rb'name="csrf_token" value="([^\"]+)"',
            resp.body).group(1).decode()
        return session_cookie, csrf_token

    def get(self, path, session_cookie, query=None):
        return self.app.handle(self.request(
            "GET", path, headers={"Cookie": session_cookie},
            query=query or {}))

    def post(self, path, session_cookie, csrf_token, form=None):
        payload = dict(form or {})
        payload["csrf_token"] = csrf_token
        return self.app.handle(self.request(
            "POST", path, form=payload,
            headers={"Cookie": session_cookie}))

    def post_no_csrf(self, path, session_cookie, form=None):
        return self.app.handle(self.request(
            "POST", path, form=dict(form or {}),
            headers={"Cookie": session_cookie}))

    def audit_entries(self):
        path = self.root / "ui-config" / "audit.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines()
                if line.strip()]

    def center_config(self):
        return center_store.load_center_config(self.root)


class TestSettingsPage(SettingsUiFixture):
    """Tiêu chí 1 + 9: trang Cài đặt chung 6 nhóm đúng thứ tự; nhóm
    File chỉ hiển thị + cảnh báo 80%."""

    def test_six_groups_in_order_and_no_new_tab(self):
        session_cookie, _ = self.login()
        html = self.get("/settings", session_cookie).body.decode()
        self.assertIn("Cài đặt chung", html)
        # (GD4 03/12/2026) Trang vẫn tên "Cài đặt chung"; cụm
        # "Cài đặt giao diện" nay là mục con đã duyệt trong nhóm 5,
        # không còn là tên trang/liên kết cũ bị cấm ở T3f.
        self.assertIn("<h1>Cài đặt chung</h1>", html)
        self.assertIn("<h3>Cài đặt giao diện</h3>", html)
        headings = ["1. Dọn dẹp", "2. File", "3. Việc quá hạn",
                    "4. Cảnh báo", "5. Giao diện", "6. Đồng bộ"]
        positions = [html.index(h) for h in headings]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("Giờ dọn cố định 21:00", html)
        self.assertIn("Không có ô đặt giờ", html)
        # Không lên thanh tab.
        self.assertNotIn('data-tab="settings"', html)
        # Link trang chính đổi tên.
        page = self.get("/", session_cookie).body.decode()
        self.assertIn('href="/settings"', page)
        self.assertIn("Cài đặt chung", page)
        self.assertNotIn("Cài đặt giao diện", page)
        # Thanh tab vẫn 6 tab (v0.6.0, T3i: thêm tab Chat).
        for tab in ("Tất cả", "Trung tâm", "Chat", "Zalo", "Telegram",
                    "Cảnh báo"):
            self.assertIn(tab, page)

    def test_prune_form_defaults_and_last_prune_line(self):
        session_cookie, _ = self.login()
        html = self.get("/settings", session_cookie).body.decode()
        self.assertIn('<option value="sun" selected>Chủ nhật</option>',
                      html)
        self.assertIn('<option value="30" selected>30 ngày</option>',
                      html)
        self.assertIn('value="80"', html)
        self.assertIn('value="24"', html)
        self.assertIn("Chưa dọn lần nào.", html)
        self.assertIn("Dọn ngay", html)

    def test_file_group_display_only_and_no_edit_field(self):
        session_cookie, _ = self.login()
        html = self.get("/settings", session_cookie).body.decode()
        # (02/12/2026 — gioi han nang len 200 MB/file, kho 4 GB;
        # bytes file vao sao luu hang ngay; thu muc luu file va
        # thu muc sao luu sua duoc o nhom File.)
        self.assertIn("200 MB/file", html)
        self.assertIn("4 GB", html)
        self.assertIn("Telegram tối đa 20 MB", html)
        self.assertIn("vào sao lưu hằng ngày", html)
        self.assertIn('name="file_store_dir"', html)
        self.assertIn('name="backup_dir"', html)
        for bad in ("max_file_bytes", "max_file_store", "max-file",
                    'name="file_limit"'):
            self.assertNotIn(bad, html)

    def test_file_warning_at_80_percent(self):
        with mock.patch.object(center_store, "MAX_FILE_STORE_BYTES",
                               1000):
            self.store.save_file("owner", "a.bin", b"x" * 850)
            session_cookie, _ = self.login()
            html = self.get("/settings", session_cookie).body.decode()
            self.assertIn('class="error"', html)
            self.assertIn("từ 80% trở lên", html)
            self.assertIn("Đã dùng 850 byte", html)
            self.assertIn("Còn trống 150 byte", html)

    def test_file_warning_absent_below_threshold(self):
        session_cookie, _ = self.login()
        html = self.get("/settings", session_cookie).body.decode()
        self.assertNotIn('class="error"', html)

    def test_sync_group_shows_10s_and_60s(self):
        session_cookie, _ = self.login()
        html = self.get("/settings", session_cookie).body.decode()
        self.assertIn("10 giây", html)
        self.assertIn("60 giây", html)
        self.assertIn("nằm phía Muse", html)


class TestSettingsCenterApi(SettingsUiFixture):
    """Tiêu chí 2: đổi cài đặt có hiệu lực ngay + audit 1 dòng/khóa;
    ngoài khoảng/khóa lạ -> 400, không ghi gì."""

    def test_change_two_keys_writes_two_audit_lines(self):
        session_cookie, csrf = self.login()
        resp = self.post("/api/settings/center", session_cookie, csrf,
                         {"prune_day": "fri",
                          "prune_retention_days": "7"})
        self.assertEqual(resp.status, 302)
        config = self.center_config()
        self.assertEqual(config["prune_day"], "fri")
        self.assertEqual(config["prune_retention_days"], 7)
        entries = self.audit_entries()
        self.assertEqual(len(entries), 2)
        actions = sorted(e["action"] for e in entries)
        self.assertEqual(actions, ["center_settings_prune_day",
                                   "center_settings_prune_retention_days"])
        for entry in entries:
            self.assertEqual(entry["bot_id"], "center")
            self.assertEqual(entry["result"], "ok")
        day = next(e for e in entries
                   if e["action"] == "center_settings_prune_day")
        self.assertIn("Chủ nhật", day["before"])
        self.assertIn("Thứ sáu", day["after"])

    def test_change_near_full_and_overdue(self):
        session_cookie, csrf = self.login()
        resp = self.post("/api/settings/center", session_cookie, csrf,
                         {"prune_near_full_pct": "75",
                          "overdue_severe_hours": "48"})
        self.assertEqual(resp.status, 302)
        config = self.center_config()
        self.assertEqual(config["prune_near_full_fraction"], 0.75)
        self.assertEqual(config["overdue_severe_hours"], 48)
        entries = self.audit_entries()
        self.assertEqual(len(entries), 2)
        pct = next(e for e in entries
                   if "near_full" in e["action"])
        self.assertIn("80%", pct["before"])
        self.assertIn("75%", pct["after"])

    def test_unchanged_value_writes_no_audit_line(self):
        session_cookie, csrf = self.login()
        resp = self.post("/api/settings/center", session_cookie, csrf,
                         {"prune_day": "sun"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(self.audit_entries(), [])

    def test_out_of_range_rejected_nothing_written(self):
        session_cookie, csrf = self.login()
        for bad in ({"prune_retention_days": "45"},
                    {"prune_near_full_pct": "49"},
                    {"prune_near_full_pct": "96"},
                    {"overdue_severe_hours": "0"},
                    {"overdue_severe_hours": "169"},
                    {"prune_day": "ngay-mai"}):
            resp = self.post("/api/settings/center", session_cookie,
                             csrf, bad)
            self.assertEqual(resp.status, 400, bad)
        config = self.center_config()
        self.assertEqual(config["prune_day"], "sun")
        self.assertEqual(config["prune_retention_days"], 30)
        self.assertEqual(config["prune_near_full_fraction"], 0.8)
        self.assertEqual(config["overdue_severe_hours"], 24)
        self.assertEqual(self.audit_entries(), [])
        self.assertFalse((self.root / "ui-config"
                          / "center.json").exists())

    def test_unknown_key_rejects_whole_operation(self):
        session_cookie, csrf = self.login()
        resp = self.post("/api/settings/center", session_cookie, csrf,
                         {"prune_day": "fri", "khoa-la": "1"})
        self.assertEqual(resp.status, 400)
        self.assertEqual(self.center_config()["prune_day"], "sun")
        self.assertEqual(self.audit_entries(), [])

    def test_non_numeric_rejected(self):
        session_cookie, csrf = self.login()
        resp = self.post("/api/settings/center", session_cookie, csrf,
                         {"prune_retention_days": "abc"})
        self.assertEqual(resp.status, 400)
        self.assertEqual(self.audit_entries(), [])

    def test_no_csrf_rejected_and_get_not_allowed(self):
        session_cookie, csrf = self.login()
        resp = self.post_no_csrf("/api/settings/center", session_cookie,
                                 {"prune_day": "fri"})
        self.assertEqual(resp.status, 403)
        self.assertEqual(self.center_config()["prune_day"], "sun")
        resp = self.get("/api/settings/center", session_cookie)
        self.assertEqual(resp.status, 405)


class TestPruneNow(SettingsUiFixture):
    """Tiêu chí 6: nút "Dọn ngay" — dọn chạy + hiện kết quả + ghi
    prune_state trigger manual."""

    def test_prune_now_runs_and_shows_last_prune(self):
        self.store.append_message("owner", "hoi", None, None, "tin cu",
                                  "m-aaaaaaaaaa04")
        rows = self.store.read_events()
        for row in rows:
            row["at"] = _old_iso(40)
        path = self.root / "data" / "center" / "events.jsonl"
        path.write_text("".join(
            json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
            encoding="utf-8")
        session_cookie, csrf = self.login()
        resp = self.post("/api/prune-now", session_cookie, csrf, {})
        self.assertEqual(resp.status, 302)
        state = center_store.read_prune_state(self.root)
        self.assertEqual(state["last_prune_trigger"], "manual")
        self.assertEqual(state["last_prune_result"]["events_pruned"], 1)
        html = self.get("/settings", session_cookie).body.decode()
        self.assertIn("Dọn tay", html)
        self.assertIn("cắt 1 sự kiện", html)
        # Lần dọn KHÔNG ghi audit.
        self.assertEqual(self.audit_entries(), [])

    def test_prune_now_requires_csrf_and_post(self):
        session_cookie, csrf = self.login()
        resp = self.post_no_csrf("/api/prune-now", session_cookie, {})
        self.assertEqual(resp.status, 403)
        self.assertIsNone(center_store.read_prune_state(self.root))
        resp = self.get("/api/prune-now", session_cookie)
        self.assertEqual(resp.status, 405)


class TestTimerUnits(unittest.TestCase):
    """Tiêu chí 4 (phần hẹn giờ thật): 2 đơn vị hệ thống đúng mẫu —
    kiểm tra bằng file (agent PC kiểm tra systemctl + timedatectl
    khi cài, xem BAN-GIAO-T3f.md)."""

    def test_timer_and_service_units(self):
        base = Path(__file__).resolve().parents[2] / "pc" / "systemd"
        timer = (base / "center-prune.timer").read_text(encoding="utf-8")
        self.assertIn("OnCalendar=*-*-* 21:00:00", timer)
        self.assertIn("Persistent=true", timer)
        self.assertIn("Unit=center-prune.service", timer)
        service = (base / "center-prune.service").read_text(
            encoding="utf-8")
        self.assertIn("Type=oneshot", service)
        self.assertIn("pc.center.prune_runner", service)
        self.assertIn("--root", service)


class TestSettings360px(SettingsUiFixture):
    """Tiêu chí 8: kiểm 360px bằng test (theo mẫu test T3 — đo bằng
    font Liberation; trình duyệt thật kiểm ở lớp 2 sau khi áp PC)."""

    def test_headings_and_buttons_fit_360px(self):
        from PIL import ImageFont
        font = ImageFont.truetype(
            "/usr/share/fonts/truetype/liberation/"
            "LiberationSans-Regular.ttf", 17)
        # Khung trang 360px trừ lề: nhãn dài nhất trong trang Cài
        # đặt chung phải vừa 1 hàng (input/select width 100% nên
        # không tràn theo chiều ngang).
        budget = 360 - 20
        for label in ("1. Dọn dẹp", "2. File", "3. Việc quá hạn",
                      "4. Cảnh báo", "5. Giao diện", "6. Đồng bộ",
                      "Tự dọn khi kho gần đầy (%)",
                      "Quá hạn bao lâu thì tính là nặng (giờ)",
                      "Giờ dọn cố định 21:00 (giờ Asia/Saigon)."):
            width = font.getlength(label)
            self.assertLessEqual(width, budget,
                                 "%s rộng %s > %s" % (label, width, budget))
        session_cookie, _ = self.login()
        html = self.get("/settings", session_cookie).body.decode()
        self.assertIn("Dọn ngay", html)
        self.assertIn('name="viewport"', html)
        # Input/select co theo khung (không chiều rộng cố định).
        self.assertIn("width: 100%", APP_CSS)
        # Không có chiều rộng px cố định trong HTML trang settings.
        self.assertNotRegex(html, r'style="[^"]*width:\s*\d+px')


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Test chặng T3g (v0.5.0): nhóm Cảnh báo + Đồng bộ đợt 2 + ĐX-02/ĐX-03.

Chạy bằng: python3 -m unittest tests.unit.test_center_t3g
Chuẩn: unittest, stdlib-only, không socket, không secret thật.

Bao phủ 4 tiêu chí PLAN T3g: đổi ngưỡng cảnh báo quota trên UI ->
hiệu lực ngay + audit 1 dòng; ngoài 50-95 -> 400, không ghi; file
alert_settings.json thiếu/hỏng -> về mặc định 80%, không crash;
nhóm Đồng bộ chỉ hiển thị 10 giây/60 giây; kiểm 360px bằng test;
cổng chặn: trang Cài đặt chung đủ 6 nhóm theo thiết kế v0.5.0.
+ ĐX-02 (nhãn "đã lưu trữ M việc đã xong/hủy" ở "Lần dọn cuối") và
ĐX-03 (step="1" + gợi ý số nguyên cho cả 2 ô nhập %).
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pc.ui import ui_store
from tests.unit.test_center_t3f import SettingsUiFixture, _iso


class TestAlertSettingsStore(unittest.TestCase):
    """Ngưỡng cảnh báo quota ở tầng store: mặc định, hỏng -> mặc
    định, validate, lưu (flock + tmp+rename, quyền 600)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "ui-config").mkdir()

    def _write_alerts(self, data):
        (self.root / "ui-config" / "alert_settings.json").write_text(
            json.dumps(data), encoding="utf-8")

    def test_defaults_when_file_missing(self):
        self.assertEqual(ui_store.load_alert_settings(self.root), 0.8)

    def test_corrupt_or_out_of_range_falls_back_no_crash(self):
        for bad in ({"quota_warn_fraction": 0.4},
                    {"quota_warn_fraction": 0.96},
                    {"quota_warn_fraction": "80"},
                    {"quota_warn_fraction": True},
                    {"quota_warn_fraction": None}):
            self._write_alerts(bad)
            self.assertEqual(
                ui_store.load_alert_settings(self.root), 0.8, bad)
        (self.root / "ui-config" / "alert_settings.json").write_text(
            "{hong", encoding="utf-8")
        self.assertEqual(ui_store.load_alert_settings(self.root), 0.8)

    def test_validate_rejects_unknown_key_and_bad_values(self):
        clean, error = ui_store.validate_alert_settings_updates(
            {"quota_warn_fraction": 0.8, "khoa-la": 1})
        self.assertIsNone(clean)
        self.assertIn("không hợp lệ", error)
        for bad in ({"quota_warn_fraction": 0.49},
                    {"quota_warn_fraction": 0.96},
                    {"quota_warn_fraction": "0.8"},
                    {"quota_warn_fraction": True}):
            clean, error = ui_store.validate_alert_settings_updates(bad)
            self.assertIsNone(clean, bad)
            self.assertIsNotNone(error, bad)
        clean, error = ui_store.validate_alert_settings_updates(
            {"quota_warn_fraction": 0.5})
        self.assertIsNone(error)
        self.assertEqual(clean["quota_warn_fraction"], 0.5)
        clean, error = ui_store.validate_alert_settings_updates(
            {"quota_warn_fraction": 0.95})
        self.assertIsNone(error)
        self.assertEqual(clean["quota_warn_fraction"], 0.95)

    def test_save_round_trip_keeps_unknown_keys_and_mode_600(self):
        self._write_alerts({"version": 1, "khoa-cu-la": "giu-lai"})
        fraction = ui_store.save_alert_settings(
            self.root, {"quota_warn_fraction": 0.75})
        self.assertEqual(fraction, 0.75)
        raw = json.loads((self.root / "ui-config"
                          / "alert_settings.json").read_text(
                              encoding="utf-8"))
        # Khoa la DA CO trong file duoc giu nguyen (cung mau GC-02).
        self.assertEqual(raw.get("khoa-cu-la"), "giu-lai")
        self.assertEqual(raw.get("quota_warn_fraction"), 0.75)
        self.assertEqual((self.root / "ui-config" / "alert_settings.json")
                         .stat().st_mode & 0o777, 0o600)


class TestQuotaWarnFraction(unittest.TestCase):
    """Tiêu chí 1 (mức tính): ngưỡng mới đổi cờ cảnh báo ngay."""

    def test_default_80_percent_warns(self):
        quota = ui_store.quota_estimate_from_counters(
            {"month_received": 2400, "month_sent": 0}, "zalo")
        self.assertEqual(quota["pct"], 80)
        self.assertTrue(quota["warn"])

    def test_higher_threshold_clears_warn(self):
        counters = {"month_received": 2400, "month_sent": 0}
        self.assertFalse(ui_store.quota_estimate_from_counters(
            counters, "zalo", warn_fraction=0.9)["warn"])
        self.assertFalse(ui_store.quota_estimate_from_counters(
            counters, "zalo", warn_fraction=0.95)["warn"])
        self.assertTrue(ui_store.quota_estimate_from_counters(
            counters, "zalo", warn_fraction=0.8)["warn"])

    def test_invalid_fraction_falls_back_to_default(self):
        counters = {"month_received": 2400, "month_sent": 0}
        for bad in (None, "0.9", True, 0, 1.5):
            quota = ui_store.quota_estimate_from_counters(
                counters, "zalo", warn_fraction=bad)
            self.assertTrue(quota["warn"], bad)

    def test_quota_estimate_reads_file_threshold(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "ui-config").mkdir()
        (root / "ui-config" / "alert_settings.json").write_text(
            json.dumps({"quota_warn_fraction": 0.9}), encoding="utf-8")
        counters = {"month_received": 2400, "month_sent": 0}
        with mock.patch.object(ui_store, "bot_counters",
                               return_value=counters):
            quota = ui_store.quota_estimate(root, "bot-a", "zalo")
        self.assertFalse(quota["warn"])


class TestSettingsAlertsApi(SettingsUiFixture):
    """Tiêu chí 1: đổi ngưỡng trên UI -> hiệu lực ngay + audit 1 dòng;
    ngoài khoảng/khóa lạ/số thập phân -> 400, không ghi gì."""

    def test_change_threshold_writes_one_audit_line(self):
        session_cookie, csrf = self.login()
        resp = self.post("/api/settings/alerts", session_cookie, csrf,
                         {"quota_warn_pct": "75"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(ui_store.load_alert_settings(self.root), 0.75)
        entries = self.audit_entries()
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["action"],
                         "alert_settings_quota_warn_fraction")
        self.assertEqual(entry["bot_id"], "center")
        self.assertEqual(entry["result"], "ok")
        self.assertIn("80%", entry["before"])
        self.assertIn("75%", entry["after"])

    def test_unchanged_value_writes_no_audit(self):
        session_cookie, csrf = self.login()
        resp = self.post("/api/settings/alerts", session_cookie, csrf,
                         {"quota_warn_pct": "80"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(self.audit_entries(), [])

    def test_out_of_range_and_decimal_rejected_no_write(self):
        session_cookie, csrf = self.login()
        for bad in ("49", "96", "80.5", "abc"):
            resp = self.post("/api/settings/alerts", session_cookie, csrf,
                             {"quota_warn_pct": bad})
            self.assertEqual(resp.status, 400, bad)
        self.assertFalse(
            (self.root / "ui-config" / "alert_settings.json").exists())
        self.assertEqual(self.audit_entries(), [])

    def test_unknown_key_rejected(self):
        session_cookie, csrf = self.login()
        resp = self.post("/api/settings/alerts", session_cookie, csrf,
                         {"quota_warn_pct": "75", "khoa-la": "1"})
        self.assertEqual(resp.status, 400)
        self.assertFalse(
            (self.root / "ui-config" / "alert_settings.json").exists())
        self.assertEqual(self.audit_entries(), [])

    def test_missing_csrf_forbidden_and_get_not_allowed(self):
        session_cookie, _ = self.login()
        resp = self.post_no_csrf("/api/settings/alerts", session_cookie,
                                 {"quota_warn_pct": "75"})
        self.assertEqual(resp.status, 403)
        resp = self.get("/api/settings/alerts", session_cookie)
        self.assertEqual(resp.status, 405)


class TestSettingsAlertsPage(SettingsUiFixture):
    """Tiêu chí 1 + 4 (cổng chặn): form cảnh báo thật, đủ 6 nhóm,
    nhóm Đồng bộ chỉ hiển thị; ĐX-03 cho cả 2 ô nhập %."""

    def test_alerts_form_and_no_dot2_placeholder(self):
        session_cookie, _ = self.login()
        html = self.get("/settings", session_cookie).body.decode()
        self.assertIn('action="/api/settings/alerts"', html)
        self.assertIn('name="quota_warn_pct"', html)
        self.assertIn('value="80"', html)
        self.assertIn("Ngưỡng cảnh báo quota", html)
        self.assertIn("Nhập số nguyên 50–95", html)
        # Không còn khung "đợt 2" nào trên trang Cài đặt chung.
        self.assertNotIn("đợt 2", html)
        self.assertNotIn("Đợt 2", html)
        # Cổng chặn T3g: đủ 6 nhóm theo đúng thứ tự.
        headings = ["1. Dọn dẹp", "2. File", "3. Việc quá hạn",
                    "4. Cảnh báo", "5. Giao diện", "6. Đồng bộ"]
        positions = [html.index(h) for h in headings]
        self.assertEqual(positions, sorted(positions))

    def test_sync_group_display_only(self):
        session_cookie, _ = self.login()
        html = self.get("/settings", session_cookie).body.decode()
        self.assertIn("10 giây", html)
        self.assertIn("60 giây", html)
        self.assertIn("nằm phía Muse", html)
        # Nhóm Đồng bộ không có ô sửa: không input nào trong nhóm 6.
        # (T3m ĐX-07: tiêu đề nhóm mang id neo.)
        # (Link chung 21/11 — D-LC-16: nhóm 7 "Link chung" có form
        # riêng nằm SAU nhóm 6, nên chỉ cắt tới tiêu đề nhóm 7.)
        sync_part = html.split(
            '<h2 id="nhom-dong-bo">6. Đồng bộ</h2>', 1)[1].split(
            '<h2 id="nhom-link-chung">7. Link chung</h2>', 1)[0]
        self.assertNotIn("<input", sync_part)

    def test_both_percent_inputs_step_1_and_hint(self):
        # ĐX-03: cả 2 ô nhập % đều chặn số thập phân ngay ở giao diện
        # (step="1" + gợi ý); máy chủ vẫn giữ 400 với "80.5".
        session_cookie, _ = self.login()
        html = self.get("/settings", session_cookie).body.decode()
        for name in ("prune_near_full_pct", "quota_warn_pct"):
            start = html.index('name="%s"' % name)
            tag_start = html.rfind("<input", 0, start)
            tag = html[tag_start:html.index(">", start) + 1]
            self.assertIn('step="1"', tag, name)
        self.assertEqual(html.count("Nhập số nguyên 50–95"), 2)


class TestThresholdEffectOnCard(SettingsUiFixture):
    """Tiêu chí 1 (hiệu lực ngay, đầu-cuối qua UI): chip "Sắp hết"
    trên thẻ bot đổi theo ngưỡng mới."""

    def _seed_quota_rows(self, count):
        # month_received chỉ đếm tin Muse ĐÃ LẤY (seq <= fetched_seq)
        # nên phải ghi fetch state với served_seq >= số dòng đã ghi.
        (self.root / "gateway-fetch-state.json").write_text(
            json.dumps({"bot-a": {"served_seq": count}}), encoding="utf-8")
        rows = []
        for i in range(count):
            rows.append({
                "seq": i + 1,
                "received_at": _iso(self.now - 60),
                "event_id": "ev%d" % (i + 1),
                "record": {
                    "chat_id": "chat1", "chat_title": "Nhóm 1",
                    "sender_id": "s1", "sender_name": "Bạn A",
                    "text": "xin chào",
                    "event_id": "ev%d" % (i + 1),
                    "received_at": _iso(self.now - 60),
                },
            })
        (self.root / "data" / "bot-a" / "queue.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
            encoding="utf-8")

    def test_card_warn_follows_threshold(self):
        # Quota giả lập 10 tin/tháng: 9 tin đã dùng -> 90%: cảnh báo
        # ở ngưỡng 80%, hết cảnh báo khi đổi lên 95%.
        with mock.patch.object(ui_store, "ZALO_MONTHLY_QUOTA", 10):
            self._seed_quota_rows(9)
            session_cookie, csrf = self.login()
            page = self.get("/", session_cookie).body.decode()
            self.assertIn("Sắp hết", page)
            resp = self.post("/api/settings/alerts", session_cookie, csrf,
                             {"quota_warn_pct": "95"})
            self.assertEqual(resp.status, 302)
            page = self.get("/", session_cookie).body.decode()
            self.assertNotIn("Sắp hết", page)


class TestLastPruneLineDx02(SettingsUiFixture):
    """ĐX-02: nhãn "đã lưu trữ M việc đã xong/hủy" trong dòng
    "Lần dọn cuối" (trường events_archived đếm snapshot việc)."""

    def test_last_prune_line_names_finished_tasks(self):
        (self.root / "data" / "center").mkdir(parents=True, exist_ok=True)
        (self.root / "data" / "center" / "prune_state.json").write_text(
            json.dumps({
                "last_prune_at": _iso(self.now),
                "last_prune_trigger": "manual",
                "last_prune_result": {"files_deleted": 2,
                                      "bytes_freed": 100,
                                      "events_pruned": 5,
                                      "events_archived": 3},
            }), encoding="utf-8")
        session_cookie, _ = self.login()
        html = self.get("/settings", session_cookie).body.decode()
        self.assertIn("(đã lưu trữ 3 việc đã xong/hủy)", html)
        self.assertNotIn("(lưu trữ 3 việc)", html)


class TestSettings360pxT3g(SettingsUiFixture):
    """Tiêu chí 3: kiểm 360px bằng test cho 2 nhóm đợt 2 (theo mẫu
    test T3f — đo bằng font Liberation; trình duyệt thật kiểm ở lớp 2
    sau khi áp PC)."""

    def test_alerts_and_sync_labels_fit_360px(self):
        from PIL import ImageFont
        font = ImageFont.truetype(
            "/usr/share/fonts/truetype/liberation/"
            "LiberationSans-Regular.ttf", 17)
        # Khung trang 360px trừ lề: nhãn nhóm 4 + 6 phải vừa 1 hàng.
        budget = 360 - 20
        for label in ("4. Cảnh báo", "6. Đồng bộ",
                      "Ngưỡng cảnh báo quota (%)",
                      "Lưu cảnh báo"):
            width = font.getlength(label)
            self.assertLessEqual(width, budget,
                                 "%s rộng %s > %s" % (label, width, budget))
        session_cookie, _ = self.login()
        html = self.get("/settings", session_cookie).body.decode()
        self.assertIn("Lưu cảnh báo", html)
        self.assertIn('name="viewport"', html)
        self.assertNotRegex(html, r'style="[^"]*width:\s*\d+px')


if __name__ == "__main__":
    unittest.main()

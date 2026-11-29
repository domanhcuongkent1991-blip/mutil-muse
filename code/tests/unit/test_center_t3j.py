#!/usr/bin/env python3
"""Test chặng T3j (v0.6.0): mật khẩu xem mã (b) + ngoại lệ F18(3).

Chạy bằng: python3 -m unittest tests.unit.test_center_t3j
Chuẩn: unittest, stdlib-only, không socket ra ngoài, không secret thật
(mã dùng trong test là mã giả do test tự sinh, không phải mã thật).

Bao phủ 14 tiêu chí PLAN T3j (13 mục kiểm chứng + cổng): nút "Xem
mã"/dòng "Chưa đặt mật khẩu xem mã"; hiện cả cặp mã + no-store; tự
ẩn 30 giây + chặn xem lại; sai mật khẩu + khóa 5 lần/15 phút/900
giây; audit đủ 1 dòng mỗi lần xem; dòng nhắc "đã xem — chưa xoay" +
quá 24 giờ -> đỏ + tab Cảnh báo mức nghiêm trọng + khóa lượt xem
mới; xoay mã -> mã cũ chết + xem lại phải xem mã mới + không khôi
phục mã cũ; CLI đặt/đổi/đặt lại mật khẩu xem mã; file trạng thái
hỏng/thiếu -> fail-closed + quy tắc khôi phục backup (C-25); không
có route GET nào trả mã; kiểm 360px bằng test đo chữ; bfcache
(pageshow persisted); suite xanh (chạy toàn bộ ở cuối chặng).
"""

import getpass
import json
import os
import re
import stat
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

from pc.center import center_store
from pc.ui import set_view_secret_password, ui_app, ui_auth, ui_store
from pc.ui.ui_auth import hash_password
from tests.unit.test_center_t3f import (
    PASSWORD, SettingsUiFixture, _iso,
)

VIEW_PASSWORD = "mat-khau-xem-ma-t3j"  # mat khau XEM MA chi dung trong test
ACCOUNT = "muse-chinh"
VIEW_URL = "/center/accounts/%s/view-secret" % ACCOUNT
EXECUTE_URL = VIEW_URL + "/execute"
ROTATE_URL = "/center/accounts/%s/rotate-secret" % ACCOUNT


def _small_hash(password):
    """Hash scrypt rẻ cho test (n=2**10 thay vì 2**17)."""
    return hash_password(password, n=2 ** 10, r=8, p=1)


class ViewSecretFixture(SettingsUiFixture):
    """Fixture UI + tài khoản trung tâm đã có cặp mã + mật khẩu xem mã."""

    def setUp(self):
        super().setUp()
        self.fetch_secret, self.push_secret = self._seed_secrets()
        self._seed_view_password(VIEW_PASSWORD)

    def _seed_secrets(self):
        self.app._rotate_center_secrets(ACCOUNT)
        fetch = center_store.read_center_secret(
            self.root, ACCOUNT, "fetch").decode("utf-8")
        push = center_store.read_center_secret(
            self.root, ACCOUNT, "push").decode("utf-8")
        return fetch, push

    def _seed_view_password(self, password):
        path = self.root / "ui-config" / "view_secret.hash"
        path.write_text(_small_hash(password) + "\n", encoding="utf-8")
        os.chmod(path, 0o600)

    def _confirm_token(self, cookie):
        resp = self.get(VIEW_URL, cookie)
        self.assertEqual(resp.status, 200, resp.body[:300])
        found = re.search(rb'name="confirm_token" value="([^"]+)"',
                          resp.body)
        self.assertIsNotNone(found, resp.body[:300])
        return found.group(1).decode()

    def _view(self, cookie, csrf, password=VIEW_PASSWORD):
        token = self._confirm_token(cookie)
        return self.post(EXECUTE_URL, cookie, csrf, form={
            "confirm_token": token, "view_password": password})

    def _audit_rows(self, action=None):
        rows = ui_store.read_jsonl_rows(
            self.root / "ui-config" / "audit.jsonl")
        if action is not None:
            rows = [row for row in rows if row.get("action") == action]
        return rows

    def _view_state(self):
        state, status = ui_store.read_center_view_state(self.root)
        return state, status

    def _center_html(self, cookie):
        resp = self.get("/", cookie, query={"tab": ["center"]})
        self.assertEqual(resp.status, 200, resp.body[:200])
        return resp.body.decode("utf-8")


class TestViewSecretButton(ViewSecretFixture):
    """Tiêu chí 1: nút "Xem mã" chỉ render khi đủ điều kiện."""

    def test_button_shown_when_ready(self):
        cookie, _csrf = self.login()
        html = self._center_html(cookie)
        self.assertIn("Xem mã</a>", html)
        self.assertIn(ROTATE_URL, html)
        self.assertNotIn("Chưa đặt mật khẩu xem mã", html)

    def test_no_password_shows_hint_instead(self):
        (self.root / "ui-config" / "view_secret.hash").unlink()
        cookie, _csrf = self.login()
        html = self._center_html(cookie)
        self.assertIn("Chưa đặt mật khẩu xem mã", html)
        self.assertNotIn("/view-secret\"", html)

    def test_paused_account_still_has_button(self):
        # Tạm ngưng (chi tat co, giu ma) van duoc xem (frag-03 §4.1).
        self.app._set_center_participating(ACCOUNT, False)
        cookie, _csrf = self.login()
        html = self._center_html(cookie)
        self.assertIn("Xem mã</a>", html)
        resp = self.get(VIEW_URL, cookie)
        self.assertEqual(resp.status, 200, resp.body[:200])
        self.assertIn("Tài khoản đang tạm ngưng", resp.body.decode("utf-8"))

    def test_removed_account_has_no_button_and_404(self):
        # Gỡ hẳn (tat co + xoay ma + co center_removed): khong nut,
        # route 1/2 đều 404 chung (frag-03 §4.2).
        self.app._set_center_participating(ACCOUNT, False, removed=True)
        cookie, csrf = self.login()
        html = self._center_html(cookie)
        self.assertNotIn("Xem mã</a>", html)
        resp = self.get(VIEW_URL, cookie)
        self.assertEqual(resp.status, 404, resp.body[:200])
        self.assertEqual(self._audit_rows(), [])

    def test_account_without_secrets_has_no_button(self):
        self.app._remove_secret_file("center-%s" % ACCOUNT,
                                     "fetch_secret")
        self.app._remove_secret_file("center-%s" % ACCOUNT,
                                     "push_secret")
        cookie, _csrf = self.login()
        html = self._center_html(cookie)
        self.assertNotIn("Xem mã</a>", html)
        resp = self.get(VIEW_URL, cookie)
        self.assertEqual(resp.status, 404, resp.body[:200])


class TestViewSecretFlow(ViewSecretFixture):
    """Tiêu chí 2/3/4/5/10: luồng xem mã + khóa + audit."""

    def test_password_page_contents(self):
        cookie, _csrf = self.login()
        resp = self.get(VIEW_URL, cookie)
        self.assertEqual(resp.status, 200)
        html = resp.body.decode("utf-8")
        self.assertIn("Xem mã bí mật", html)
        self.assertIn('name="view_password"', html)
        self.assertIn('autocomplete="off"', html)
        self.assertIn('name="confirm_token"', html)
        # HM (21/11): cau "1 lan duy nhat" sai voi hanh vi moi — trang
        # nhap mat khau nay co nut hien lai o trang hien ma; xem C-01.
        self.assertIn("bấm “Hiện lại mã” để xem lại trong lúc trang "
                      "còn mở", html)
        self.assertIn("xoay mã mới ngay", html)
        self.assertIn("ghi vào nhật ký", html)
        self.assertNotIn(self.fetch_secret, html)
        self.assertNotIn(self.push_secret, html)

    def test_unknown_account_404_no_audit(self):
        cookie, _csrf = self.login()
        resp = self.get(
            "/center/accounts/khong-co/view-secret", cookie)
        self.assertEqual(resp.status, 404)
        self.assertEqual(self._audit_rows(), [])

    def test_execute_get_is_405(self):
        cookie, _csrf = self.login()
        resp = self.get(EXECUTE_URL, cookie)
        self.assertEqual(resp.status, 405)

    def test_execute_without_csrf_is_403(self):
        cookie, _csrf = self.login()
        resp = self.post_no_csrf(EXECUTE_URL, cookie, form={
            "confirm_token": "x", "view_password": VIEW_PASSWORD})
        self.assertEqual(resp.status, 403)
        self.assertEqual(
            self._audit_rows("center_secret_view"), [])

    def test_execute_bad_confirm_token_is_403(self):
        cookie, csrf = self.login()
        resp = self.post(EXECUTE_URL, cookie, csrf, form={
            "confirm_token": "sai", "view_password": VIEW_PASSWORD})
        self.assertEqual(resp.status, 403)
        self.assertIn("Xác nhận đã hết hạn", resp.body.decode("utf-8"))

    def test_correct_password_shows_both_secrets_no_store(self):
        cookie, csrf = self.login()
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 200, resp.body[:300])
        self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
        self.assertEqual(resp.headers.get("Pragma"), "no-cache")
        html = resp.body.decode("utf-8")
        self.assertIn(self.fetch_secret, html)
        self.assertIn(self.push_secret, html)
        self.assertIn("Mã lấy tin (fetch):", html)
        self.assertIn("Mã đẩy tin (push):", html)
        self.assertIn('id="view-secret-countdown">30<', html)
        self.assertIn("Sao chép", html)
        self.assertIn('id="view-secret-hide-now"', html)
        self.assertIn("Xoay mã mới ngay", html)
        self.assertIn("Chỉ dán mã vào file cấu hình của đúng tài khoản",
                      html)
        self.assertIn("Đã xem mã lúc", html)
        # HM (21/11): cau "1 lan duy nhat" sai voi hanh vi moi — trang
        # hien ma nay co nut hien lai; xem C-01.
        self.assertIn("Mã này chỉ hiện trong trang này — bấm "
                      "“Hiện lại mã”", html)
        self.assertIn('id="view-secret-show-again"', html)
        # Audit: dung 1 dong view, dung truong theo SPEC TS3.
        rows = self._audit_rows("center_secret_view")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["before"], {"has_secret": True})
        self.assertEqual(rows[0]["after"], {
            "viewed": True, "auto_hide_seconds": 30,
            "rotation_pending": True})
        self.assertEqual(rows[0]["result"], "ok")
        self.assertEqual(rows[0]["account_id"], ACCOUNT)
        # Co "da xem" da dat ngay khi trang tra ve.
        state, status = self._view_state()
        self.assertEqual(status, "ok")
        self.assertIsNotNone(
            state["accounts"][ACCOUNT]["viewed_at"])
        self.assertFalse(
            state["accounts"][ACCOUNT]["rotated_after_view"])

    def test_second_view_blocked_without_reading_secrets(self):
        cookie, csrf = self.login()
        self.assertEqual(self._view(cookie, csrf).status, 200)
        # Lay confirm token MOI truoc khi xoa file ma (route 1
        # kiem tra co ma -> lay token sau khi xoa se 404). Neu route
        # 2 doc ma truoc khi kiem tra co "da xem" thi se 404 thay vi
        # trang chan.
        token = self._confirm_token(cookie)
        self.app._remove_secret_file("center-%s" % ACCOUNT,
                                     "fetch_secret")
        self.app._remove_secret_file("center-%s" % ACCOUNT,
                                     "push_secret")
        resp = self.post(EXECUTE_URL, cookie, csrf, form={
            "confirm_token": token, "view_password": VIEW_PASSWORD})
        self.assertEqual(resp.status, 403, resp.body[:300])
        html = resp.body.decode("utf-8")
        self.assertIn("đã hiện 1 lần", html)
        rows = self._audit_rows("center_secret_view_blocked")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["after"],
                         {"reason": "already_viewed"})
        self.assertEqual(rows[0]["result"], "failed")

    def test_wrong_password_403_and_failed_audit(self):
        cookie, csrf = self.login()
        resp = self._view(cookie, csrf, password="sai-mat-khau")
        self.assertEqual(resp.status, 403)
        html = resp.body.decode("utf-8")
        self.assertIn("Mật khẩu xem mã chưa đúng", html)
        self.assertNotIn(self.fetch_secret, html)
        rows = self._audit_rows("center_secret_view_failed")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["after"],
                         {"reason": "wrong_view_password"})
        self.assertEqual(rows[0]["result"], "failed")

    def test_empty_password_counts_as_wrong(self):
        cookie, csrf = self.login()
        resp = self._view(cookie, csrf, password="")
        self.assertEqual(resp.status, 403)
        self.assertEqual(len(
            self._audit_rows("center_secret_view_failed")), 1)

    def test_five_failures_lock_900_seconds(self):
        cookie, csrf = self.login()
        for _ in range(5):
            resp = self._view(cookie, csrf, password="sai")
            self.assertEqual(resp.status, 403)
        # Lan thu 6 (ke ca dung mat khau) bi khoa.
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 403)
        self.assertIn("Thử quá nhiều lần",
                      resp.body.decode("utf-8"))
        rows = self._audit_rows("center_secret_view_locked")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["after"]["reason"],
                         "too_many_failures")
        locked_until = rows[0]["after"]["locked_until"]
        self.assertGreater(locked_until, time.time())
        self.assertLessEqual(locked_until, time.time() + 900)
        self.assertEqual(
            len(self._audit_rows("center_secret_view_failed")), 5)
        # Het khoa (dua locked_until ve qua khu) thi xem lai duoc.
        state, _status = self._view_state()
        state["locked_until"] = time.time() - 1
        ui_store.write_center_view_state(self.root, state)
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 200, resp.body[:300])

    def test_correct_password_clears_failures(self):
        cookie, csrf = self.login()
        for _ in range(2):
            self._view(cookie, csrf, password="sai")
        self.assertEqual(self._view(cookie, csrf).status, 200)
        state, _status = self._view_state()
        self.assertEqual(state["failed_attempts"], {})

    def test_audit_never_contains_secret_or_password(self):
        cookie, csrf = self.login()
        self._view(cookie, csrf)
        self._view(cookie, csrf, password="sai")
        audit_text = (self.root / "ui-config"
                      / "audit.jsonl").read_text(encoding="utf-8")
        self.assertNotIn(self.fetch_secret, audit_text)
        self.assertNotIn(self.push_secret, audit_text)
        self.assertNotIn(VIEW_PASSWORD, audit_text)
        state_text = (self.root / "ui-config"
                      / "center_view_state.json").read_text(
                          encoding="utf-8")
        self.assertNotIn(self.fetch_secret, state_text)
        self.assertNotIn(self.push_secret, state_text)
        self.assertNotIn(VIEW_PASSWORD, state_text)

    def test_only_execute_reads_secrets(self):
        # HM (21/11): rotate/join execute doc lai ma sau khi xoay de
        # hien — qua helper chung; xem thiet ke §4.2/D-HM-23.
        # Khong co route GET nao tra ma (tieu chi 10): duong doc
        # secret trong ui_app chi nam trong 2 ham — handler xem ma
        # (fetch + push) + helper chung hien ma luc cap (fetch +
        # push). Kiem theo ham chua, khong assert count co dinh.
        source = (Path(__file__).resolve().parents[2] / "pc" / "ui"
                  / "ui_app.py").read_text(encoding="utf-8")
        callers = set()
        current = None
        for line in source.splitlines():
            match = re.match(r"(?:    )?def (\w+)\(", line)
            if match:
                current = match.group(1)
            elif line.startswith("class "):
                current = None
            if "read_center_secret" in line:
                callers.add(current)
        self.assertEqual(
            callers,
            {"_handle_center_view_secret",
             "_read_and_render_issued_secret"})
        self.assertIn("_handle_center_view_secret", source)


class TestViewStateFailClosed(ViewSecretFixture):
    """Tiêu chí 9: file trạng thái hỏng/thiếu -> fail-closed + C-25."""

    def _write_state_raw(self, text):
        path = self.root / "ui-config" / "center_view_state.json"
        path.write_text(text, encoding="utf-8")

    def test_corrupt_state_refuses_without_crashing(self):
        self._write_state_raw("{hong json")
        cookie, csrf = self.login()
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 403, resp.body[:300])
        html = resp.body.decode("utf-8")
        self.assertIn("File trạng thái xem mã bị hỏng", html)
        rows = self._audit_rows("center_secret_view_blocked")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["after"]["reason"],
                         "view_state_corrupt")
        # Trang Trung tam van mo duoc (khong sap trang).
        self.assertEqual(
            self.get("/", cookie, query={"tab": ["center"]}).status, 200)

    def test_missing_state_with_prior_view_audit_refuses(self):
        cookie, csrf = self.login()
        self.assertEqual(self._view(cookie, csrf).status, 200)
        (self.root / "ui-config"
         / "center_view_state.json").unlink()
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 403)
        rows = self._audit_rows("center_secret_view_blocked")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["after"]["reason"],
                         "view_state_missing")

    def test_missing_state_without_prior_view_allows_first_view(self):
        # Cai moi/nang cap: file chua tung ton tai + khong co dong
        # audit xem nao -> cho xem lan dau. Dung file ma ghi tay de
        # khong tao file trang thai qua _rotate_center_secrets.
        cookie, csrf = self.login()
        state_path = self.root / "ui-config" / "center_view_state.json"
        if state_path.exists():
            state_path.unlink()
        self.assertEqual(self._audit_rows("center_secret_view"), [])
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 200, resp.body[:300])
        self.assertIn(self.fetch_secret, resp.body.decode("utf-8"))

    def test_restored_from_backup_refuses_until_rotate(self):
        # C-25: dau khoi phuc + ma cu hon moc khoi phuc -> tu choi
        # xem cho toi khi xoay ma (du audit khong co dong xem).
        # Dua mtime file ma ve qua khu de moc khoi phuc chac chan
        # moi hon ma cu (tranh race cung giay).
        cookie, csrf = self.login()
        old_mtime = time.time() - 3600
        for kind in ("fetch_secret", "push_secret"):
            path = self.root / "secrets" / (
                "center-%s.%s" % (ACCOUNT, kind))
            os.utime(path, (old_mtime, old_mtime))
        marker = {"restored_at": time.time()}
        (self.root / "ui-config"
         / "center_view_restored.json").write_text(
             json.dumps(marker), encoding="utf-8")
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 403)
        self.assertIn("khôi phục backup",
                      resp.body.decode("utf-8"))
        rows = self._audit_rows("center_secret_view_blocked")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["after"]["reason"],
                         "restored_from_backup")
        # Xoay ma moi (mtime moi hon moc khoi phuc) thi xem duoc.
        token_resp = self.get(ROTATE_URL, cookie)
        token = re.search(
            rb'name="confirm_token" value="([^"]+)"',
            token_resp.body).group(1).decode()
        resp = self.post(ROTATE_URL + "/execute", cookie, csrf,
                         form={"confirm_token": token})
        self.assertEqual(resp.status, 200, resp.body[:300])
        # HM (21/11): POST rotate execute HIEN ma moi nen xem lai bi
        # chan vi shown_at_issue (D-HM-19) — thiet ke §7.2 bo sot test
        # nay; muon xem ma moi thi xoay thang 1 lan nua (khong hien ma)
        # de co cu sach, roi xem duoc.
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 403)
        self.assertEqual(
            self._audit_rows("center_secret_view_blocked")[-1]["after"]
            ["reason"], "shown_at_issue")
        self.app._rotate_center_secrets(ACCOUNT)
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 200, resp.body[:300])

    def test_transfer_active_only_warns(self):
        # Q-V060-25: dang chuyen bot van cho xem, chi nhac.
        transfers = {"version": 1, "transfers": {"tr-1": {
            "transfer_id": "tr-1", "bot_id": "bot-a",
            "status": "active",
            "from_account_id": ACCOUNT, "to_account_id": "muse-phu",
            "expires_at": _iso(time.time() + 3600)}}}
        (self.root / "ui-config" / "transfers.json").write_text(
            json.dumps(transfers), encoding="utf-8")
        cookie, csrf = self.login()
        resp = self.get(VIEW_URL, cookie)
        self.assertIn("Đang có luồng chuyển bot",
                      resp.body.decode("utf-8"))
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 200, resp.body[:300])
        self.assertIn("Đang có luồng chuyển bot",
                      resp.body.decode("utf-8"))


class TestRotationAfterView(ViewSecretFixture):
    """Tiêu chí 6/7: dòng nhắc "đã xem — chưa xoay" + xoay mã."""

    def _rotate(self, cookie, csrf):
        token_resp = self.get(ROTATE_URL, cookie)
        self.assertEqual(token_resp.status, 200)
        token = re.search(
            rb'name="confirm_token" value="([^"]+)"',
            token_resp.body).group(1).decode()
        resp = self.post(ROTATE_URL + "/execute", cookie, csrf,
                         form={"confirm_token": token})
        self.assertEqual(resp.status, 200, resp.body[:300])
        return resp

    def test_reminder_until_rotate_then_gone(self):
        cookie, csrf = self.login()
        self.assertEqual(self._view(cookie, csrf).status, 200)
        html = self._center_html(cookie)
        self.assertIn("Đã xem mã lúc", html)
        self.assertIn("chưa xoay mã mới", html)
        # Trang xac nhan xoay ghi ro ma cu vua duoc xem luc nao.
        resp = self.get(ROTATE_URL, cookie)
        self.assertIn("Mã cũ vừa được xem lúc",
                      resp.body.decode("utf-8"))
        old_fetch, old_push = self.fetch_secret, self.push_secret
        self._rotate(cookie, csrf)
        html = self._center_html(cookie)
        self.assertNotIn("chưa xoay mã mới", html)
        # Ma cu chet ngay: gia tri trong file da doi.
        new_fetch = center_store.read_center_secret(
            self.root, ACCOUNT, "fetch").decode("utf-8")
        new_push = center_store.read_center_secret(
            self.root, ACCOUNT, "push").decode("utf-8")
        self.assertNotEqual(new_fetch, old_fetch)
        self.assertNotEqual(new_push, old_push)
        # Audit xoay ghi them rotated_after_view.
        rows = self._audit_rows("center_secret_rotate")
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["after"]["rotated_after_view"])
        # HM (21/11): POST rotate execute HIEN ma moi (issue_show)
        # nen xem lai bang mat khau bi chan vi shown_at_issue —
        # thiet ke §7.2 bo sot test nay; hanh vi 200 cu khong con
        # dung theo D-HM-19.
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 403)
        rows = self._audit_rows("center_secret_view_blocked")
        self.assertEqual(rows[-1]["after"]["reason"], "shown_at_issue")
        # Xem ma MOI duoc sau khi xoay thang (khong hien ma): co cu
        # da sach, ma trong file la cap moi nhat.
        self.app._rotate_center_secrets(ACCOUNT)
        new_fetch2 = center_store.read_center_secret(
            self.root, ACCOUNT, "fetch").decode("utf-8")
        new_push2 = center_store.read_center_secret(
            self.root, ACCOUNT, "push").decode("utf-8")
        self.assertNotEqual(new_fetch2, new_fetch)
        self.assertNotEqual(new_push2, new_push)
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 200)
        html = resp.body.decode("utf-8")
        self.assertIn(new_fetch2, html)
        self.assertIn(new_push2, html)
        self.assertNotIn(old_fetch, html)
        self.assertNotIn(old_push, html)

    def test_rotate_without_view_has_no_flag(self):
        cookie, csrf = self.login()
        self._rotate(cookie, csrf)
        rows = self._audit_rows("center_secret_rotate")
        self.assertEqual(len(rows), 1)
        self.assertNotIn("rotated_after_view", rows[0]["after"])
        # HM (21/11): POST rotate execute HIEN ma nen dat co
        # shown_at_issue (seam S4); co null chi dung khi xoay thang
        # bang ham (test_direct_rotate_clears_shown_at_issue).
        state, _status = self._view_state()
        self.assertIsNotNone(
            state["accounts"][ACCOUNT]["shown_at_issue"])

    def test_direct_rotate_clears_shown_at_issue(self):
        # HM (21/11): seam S4 — xoay thang bang ham (khong qua
        # handler execute, khong hien ma) xoa co cu: dat co bang
        # helper roi xoay thang, co phai ve null.
        now = time.time()
        ui_store.mark_center_secret_shown_at_issue(
            self.root, ACCOUNT, now)
        state, _status = self._view_state()
        self.assertEqual(
            state["accounts"][ACCOUNT]["shown_at_issue"], now)
        self.app._rotate_center_secrets(ACCOUNT)
        state, _status = self._view_state()
        self.assertIsNone(
            state["accounts"][ACCOUNT]["shown_at_issue"])

    def test_view_after_issue_show_blocked(self):
        # HM (21/11): seam S3 — ma da hien luc cap thi route xem ma
        # chan lai (ly do shown_at_issue), khong doc ma.
        cookie, csrf = self.login()
        self._rotate(cookie, csrf)
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 403, resp.body[:300])
        html = resp.body.decode("utf-8")
        self.assertIn("Mã này đã hiện lúc cấp", html)
        rows = self._audit_rows("center_secret_view_blocked")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["after"]["reason"], "shown_at_issue")
        self.assertEqual(rows[0]["result"], "failed")
        self.assertEqual(self._audit_rows("center_secret_view"), [])

    def test_view_after_issue_show_missing_state_blocked(self):
        # HM (21/11): seam S3b/C-02 — hien luc cap roi mat file trang
        # thai -> xem ma bi chan (fail-closed bang audit), khong doc ma.
        cookie, csrf = self.login()
        self._rotate(cookie, csrf)
        (self.root / "ui-config"
         / "center_view_state.json").unlink()
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 403, resp.body[:300])
        rows = self._audit_rows("center_secret_view_blocked")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["after"]["reason"],
                         "view_state_missing")
        self.assertEqual(self._audit_rows("center_secret_view"), [])
        # File secret con nguyen (doi chieu bang ma gia).
        self.assertIsNotNone(
            center_store.read_center_secret(self.root, ACCOUNT, "fetch"))
        self.assertIsNotNone(
            center_store.read_center_secret(self.root, ACCOUNT, "push"))

    def test_view_state_roundtrip_keeps_shown_at_issue(self):
        # HM (21/11): seam S4b/N-07, viet lai nua sau theo N2-01:
        # (a) dat co bang helper -> doc lai con nguyen; (b) luot xem
        # bi chan vi shown_at_issue -> entry (ke ca co) KHONG doi;
        # (c) luot xem dau tien binh thuong (co la None) -> dat
        # viewed_at, entry giu shown_at_issue=None.
        now = time.time()
        ui_store.mark_center_secret_shown_at_issue(
            self.root, ACCOUNT, now)
        state, status = self._view_state()
        self.assertEqual(status, "ok")
        self.assertEqual(
            state["accounts"][ACCOUNT]["shown_at_issue"], now)
        before = dict(state["accounts"][ACCOUNT])
        cookie, csrf = self.login()
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 403)
        self.assertEqual(
            self._audit_rows("center_secret_view_blocked")[-1]["after"]
            ["reason"], "shown_at_issue")
        state, _status = self._view_state()
        self.assertEqual(state["accounts"][ACCOUNT], before)
        self.assertIsNone(state["accounts"][ACCOUNT]["viewed_at"])
        (self.root / "ui-config"
         / "center_view_state.json").unlink()
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 200, resp.body[:300])
        state, _status = self._view_state()
        self.assertIsNotNone(
            state["accounts"][ACCOUNT]["viewed_at"])
        self.assertIsNone(
            state["accounts"][ACCOUNT]["shown_at_issue"])

    def test_overdue_view_goes_to_alerts_and_locks(self):
        cookie, csrf = self.login()
        self.assertEqual(self._view(cookie, csrf).status, 200)
        # Dua viewed_at ve 25 gio truoc.
        state, _status = self._view_state()
        state["accounts"][ACCOUNT]["viewed_at"] = time.time() - 25 * 3600
        ui_store.write_center_view_state(self.root, state)
        html = self._center_html(cookie)
        self.assertIn("Quá 24 giờ chưa xoay", html)
        self.assertIn('class="alert"', html)
        resp = self.get("/", cookie, query={"tab": ["alerts"]})
        self.assertEqual(resp.status, 200)
        alerts = resp.body.decode("utf-8")
        self.assertIn("mã đã xem quá hạn xoay", alerts)
        self.assertIn("nghiêm trọng", alerts)
        self.assertIn("Xoay mã mới ngay", alerts)
        # Khoa luot xem moi cho toi khi xoay xong.
        resp = self._view(cookie, csrf)
        self.assertEqual(resp.status, 403)
        rows = self._audit_rows("center_secret_view_blocked")
        self.assertEqual(rows[-1]["after"]["reason"],
                         "rotation_overdue")
        # Xoay xong thi het khoa + het canh bao.
        self._rotate(cookie, csrf)
        resp = self.get("/", cookie, query={"tab": ["alerts"]})
        self.assertNotIn("mã đã xem quá hạn xoay",
                         resp.body.decode("utf-8"))


class TestViewSecretCli(ViewSecretFixture):
    """Tiêu chí 8: CLI đặt/đổi/đặt lại mật khẩu xem mã."""

    def setUp(self):
        super().setUp()
        # CLI ghi hash bang scrypt mac dinh (2**17, cham): thay
        # bang ban re cho test.
        self._orig_set = ui_auth.set_view_secret_password
        ui_auth.set_view_secret_password = lambda root, pw, **kw: \
            self._orig_set(root, pw, n=2 ** 10, r=8, p=1)
        self.addCleanup(lambda: setattr(
            ui_auth, "set_view_secret_password", self._orig_set))

    def _run_cli(self, passwords, confirm=None):
        answers = iter(passwords)
        with mock.patch.object(getpass, "getpass",
                               side_effect=lambda prompt="": next(answers)):
            with mock.patch("builtins.input",
                            return_value=confirm or ""):
                return set_view_secret_password.main(
                    ["--root", str(self.root)])

    def _hash_path(self):
        return self.root / "ui-config" / "view_secret.hash"

    def test_cli_set_first_time(self):
        self._hash_path().unlink()
        self.assertEqual(self._run_cli(["mat-khau-moi-1",
                                        "mat-khau-moi-1"]), 0)
        stored = self._hash_path().read_text(encoding="utf-8").strip()
        self.assertTrue(stored.startswith("scrypt$"))
        self.assertEqual(stat.S_IMODE(self._hash_path().stat().st_mode),
                         0o600)
        rows = self._audit_rows("center_view_password_set")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["after"], {"scope": "all_accounts"})
        self.assertEqual(rows[0]["result"], "ok")
        self.assertTrue(ui_auth.verify_view_secret_password(
            self.root, "mat-khau-moi-1"))

    def test_cli_rejects_short_and_mismatch(self):
        before = self._hash_path().read_text(encoding="utf-8")
        self.assertEqual(self._run_cli(
            [VIEW_PASSWORD, "ngan", "ngan"]), 2)
        self.assertEqual(self._run_cli(
            [VIEW_PASSWORD, "mat-khau-moi-2", "khac-nhau"]), 2)
        self.assertEqual(self._hash_path().read_text(encoding="utf-8"),
                         before)

    def test_cli_rejects_same_as_ui_password(self):
        # Nhap dung mat khau cu de vao duong doi, roi dat trung mat
        # khau giao dien -> bi tu choi, file hash khong doi.
        before = self._hash_path().read_text(encoding="utf-8")
        self.assertEqual(self._run_cli(
            [VIEW_PASSWORD, PASSWORD, PASSWORD]), 2)
        self.assertEqual(self._hash_path().read_text(encoding="utf-8"),
                         before)

    def test_cli_change_with_correct_current(self):
        self.assertEqual(self._run_cli(
            [VIEW_PASSWORD, "mat-khau-moi-3", "mat-khau-moi-3"]), 0)
        rows = self._audit_rows("center_view_password_changed")
        self.assertEqual(len(rows), 1)
        self.assertFalse(ui_auth.verify_view_secret_password(
            self.root, VIEW_PASSWORD))
        self.assertTrue(ui_auth.verify_view_secret_password(
            self.root, "mat-khau-moi-3"))

    def test_cli_change_wrong_current_refuses(self):
        before = self._hash_path().read_text(encoding="utf-8")
        self.assertEqual(self._run_cli(["sai-mat-khau-cu"]), 2)
        self.assertEqual(self._hash_path().read_text(encoding="utf-8"),
                         before)

    def test_cli_reset_when_forgotten(self):
        self.assertEqual(self._run_cli(
            ["", "mat-khau-moi-4", "mat-khau-moi-4"],
            confirm="co"), 0)
        rows = self._audit_rows("center_view_password_reset")
        self.assertEqual(len(rows), 1)
        self.assertFalse(ui_auth.verify_view_secret_password(
            self.root, VIEW_PASSWORD))
        self.assertTrue(ui_auth.verify_view_secret_password(
            self.root, "mat-khau-moi-4"))

    def test_cli_reset_without_confirm_refuses(self):
        before = self._hash_path().read_text(encoding="utf-8")
        self.assertEqual(self._run_cli([""], confirm="khong"), 2)
        self.assertEqual(self._hash_path().read_text(encoding="utf-8"),
                         before)

    def test_cli_does_not_revoke_ui_sessions(self):
        # Doi mat khau xem ma khong dang xuat chu nhan khoi giao
        # dien (Q-V060-22: 2 mat khau doc lap).
        cookie, _csrf = self.login()
        self.assertEqual(self._run_cli(
            [VIEW_PASSWORD, "mat-khau-moi-5", "mat-khau-moi-5"]), 0)
        resp = self.get("/", cookie)
        self.assertEqual(resp.status, 200, resp.body[:200])

    def test_ui_password_cannot_open_view(self):
        # Dang nhap giao dien bang mat khau xem ma that bai; mo trang
        # xem ma bang mat khau giao dien that bai (khong dung cheo).
        cookie, csrf = self.login()
        resp = self._view(cookie, csrf, password=PASSWORD)
        self.assertEqual(resp.status, 403)
        resp = self.app.handle(self.request("GET", "/login"))
        login_csrf = re.search(
            rb'name="login_csrf" value="([^"]+)"',
            resp.body).group(1).decode()
        login_cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login",
            form={"password": VIEW_PASSWORD,
                  "login_csrf": login_csrf},
            headers={"Cookie": login_cookie}))
        self.assertNotEqual(resp.status, 302)


class TestViewSecretLayout(ViewSecretFixture):
    """Tiêu chí 11/12: kiểm 360px bằng test đo chữ + bfcache."""

    def test_pages_fit_360px(self):
        # Theo mau T3m: do chu bang font that; tu dai nhat + link
        # deu vua 340px; ma dai duoc mien vi CSS bat xuong dong o
        # moi cho (class .view-secret-value).
        from PIL import ImageFont
        font = ImageFont.truetype(
            "/usr/share/fonts/truetype/liberation/"
            "LiberationSans-Regular.ttf", 17)
        budget = 360 - 20
        cookie, csrf = self.login()
        password_html = self.get(VIEW_URL, cookie).body.decode("utf-8")
        view_html = self._view(cookie, csrf).body.decode("utf-8")
        for html in (password_html, view_html):
            self.assertNotRegex(
                html, r'style="[^"]*width:\s*\d+px')
        # Trang nhap mat khau: moi tu deu vua khung.
        text = re.sub(r"<[^>]+>", " ", password_html)
        for word in text.split():
            self.assertLessEqual(font.getlength(word), budget, word)
        # Trang hien ma: tru 2 gia tri ma (nam trong the code co
        # class view-secret-value, CSS bat xuong dong); cac tu con
        # lai deu vua khung.
        code_values = re.findall(
            r'<code class="view-secret-value"[^>]*>([^<]+)</code>',
            view_html)
        self.assertEqual(len(code_values), 2)
        stripped = re.sub(
            r'<code class="view-secret-value"[^>]*>[^<]+</code>',
            " ", view_html)
        text = re.sub(r"<[^>]+>", " ", stripped)
        for word in text.split():
            self.assertLessEqual(font.getlength(word), budget, word)
        css = (Path(__file__).resolve().parents[2] / "pc" / "ui"
               / "ui_static.py").read_text(encoding="utf-8")
        self.assertIn(".view-secret-value", css)
        self.assertIn("word-break: break-all", css)
        self.assertIn("overflow-wrap: anywhere", css)

    def test_bfcache_handler_in_js(self):
        # Tieu chi 12: APP_JS co xu ly pageshow persisted de xoa ma
        # khi quay lai tu bfcache; trang hien ma co dung id ma JS
        # dung de xoa. (Kiem bang trinh duyet that don lop 2 sau
        # khi ap PC.)
        js = ui_app.ui_static.APP_JS
        self.assertIn("pageshow", js)
        self.assertIn("persisted", js)
        self.assertIn("clearViewSecrets", js)
        self.assertIn("view-secret-countdown", js)
        # HM (21/11): seam S6 — nut "Hien lai ma" + closure giu gia
        # tri; pageshow huy closure (bfcache khong hoi sinh ma).
        self.assertIn("view-secret-show-again", js)
        self.assertIn("secretValues", js)
        self.assertIn("secretValues = null", js)
        cookie, csrf = self.login()
        html = self._view(cookie, csrf).body.decode("utf-8")
        self.assertIn('id="view-secret-values"', html)
        self.assertIn('id="view-secret-countdown"', html)
        self.assertIn('id="view-secret-hide-now"', html)
        self.assertIn('id="view-secret-show-again"', html)
        self.assertEqual(html.count("view-secret-copy"), 2)

    def test_show_again_button_in_js(self):
        # HM (21/11): seam S6 — JS hien/an/hien-lai: gia tri giu
        # trong bien closure, hien lai khoi phuc text + dem nguoc
        # 30 giay moi; khong localStorage/sessionStorage, khong goi
        # lai may chu trong doan JS xem ma.
        js = ui_app.ui_static.APP_JS
        self.assertIn("view-secret-show-again", js)
        self.assertIn("secretValues", js)
        self.assertIn("showSecrets", js)
        self.assertIn("hideSecrets", js)
        self.assertIn("startCountdown", js)
        self.assertIn("secretValues = null", js)
        section = js[js.index("Trang hiện mã bí mật"):]
        # Kiem cach dung that (localStorage./localStorage[), khong
        # tinh tu "localStorage" trong comment giai thich.
        self.assertNotIn("localStorage.", section)
        self.assertNotIn("localStorage[", section)
        self.assertNotIn("sessionStorage.", section)
        self.assertNotIn("sessionStorage[", section)
        cookie, csrf = self.login()
        html = self._view(cookie, csrf).body.decode("utf-8")
        self.assertIn('id="view-secret-show-again" hidden', html)

    def test_issue_show_page_fits_360px(self):
        # HM (21/11): seam S7-lop-1 — trang ket qua hien ma
        # (issue_show) vua 360px (mo rong test_pages_fit_360px).
        from PIL import ImageFont
        font = ImageFont.truetype(
            "/usr/share/fonts/truetype/liberation/"
            "LiberationSans-Regular.ttf", 17)
        budget = 360 - 20
        cookie, csrf = self.login()
        token_resp = self.get(ROTATE_URL, cookie)
        self.assertEqual(token_resp.status, 200)
        token = re.search(
            rb'name="confirm_token" value="([^"]+)"',
            token_resp.body).group(1).decode()
        resp = self.post(ROTATE_URL + "/execute", cookie, csrf,
                         form={"confirm_token": token})
        self.assertEqual(resp.status, 200, resp.body[:300])
        html = resp.body.decode("utf-8")
        self.assertIn('id="view-secret-show-again"', html)
        self.assertNotRegex(
            html, r'style="[^"]*width:\s*\d+px')
        code_values = re.findall(
            r'<code class="view-secret-value"[^>]*>([^<]+)</code>',
            html)
        self.assertEqual(len(code_values), 2)
        stripped = re.sub(
            r'<code class="view-secret-value"[^>]*>[^<]+</code>',
            " ", html)
        text = re.sub(r"<[^>]+>", " ", stripped)
        for word in text.split():
            self.assertLessEqual(font.getlength(word), budget, word)

    def test_no_auto_delivery_g_button(self):
        # Khong lam: nut "Nho agent PC giao ma" (g) + file
        # secret_requests.jsonl + luong giao ma tu dong. (Chu "Nho
        # agent PC giao ma moi cho tai khoan" trong trang xoay ma cu
        # la huong dan nho agent PC giao tay qua kenh an toan — khong
        # phai nut (g) — nen kiem dung nhan nut, khong kiem chuoi
        # con chung.)
        code_root = Path(__file__).resolve().parents[2] / "pc"
        for path in code_root.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("secret_requests", text, str(path))
            self.assertNotIn(">Nhờ agent PC giao mã<", text, str(path))
            self.assertNotIn('"Nhờ agent PC giao mã"', text, str(path))


class TestRotateInterrupted(ViewSecretFixture):
    """G-J6 / Q-V060-24: xoay dở giữa 2 lần ghi.

    ``_rotate_center_secrets`` ghi fetch trước, push sau (2 lần gọi
    ``_write_secret_file`` liên tiếp, không có đường khôi phục mã cũ).
    Giả lập gián đoạn: lần ghi 1 (fetch) xong, lần ghi 2 (push) lỗi.
    Kiểm: (a) mã fetch cũ đã mất, không khôi phục được; (b) cặp xoay
    dở vẫn dùng được (mỗi mã kiểm chứng độc lập); (c) xoay lại lần
    nữa cho cặp mới thứ hai.
    """

    def _read_secret(self, kind):
        value = center_store.read_center_secret(
            self.root, ACCOUNT, kind)
        self.assertIsNotNone(value, "mã %s phải đọc được" % kind)
        return value.decode("utf-8")

    def test_interrupted_rotation_between_two_writes(self):
        old_fetch, old_push = self.fetch_secret, self.push_secret
        original_write = self.app._write_secret_file
        calls = {"n": 0}

        def _fail_on_second(bot_id, suffix, content):
            calls["n"] += 1
            if calls["n"] >= 2:
                raise OSError("gián đoạn giả lập: lỗi ghi lần 2")
            return original_write(bot_id, suffix, content)

        with mock.patch.object(self.app, "_write_secret_file",
                               side_effect=_fail_on_second):
            with self.assertRaises(OSError):
                self.app._rotate_center_secrets(ACCOUNT)
        self.assertEqual(calls["n"], 2)

        # (a) Không có đường khôi phục mã cũ: fetch cũ đã bị ghi đè,
        # không còn trong bất kỳ file mã nào của tài khoản.
        mid_fetch = self._read_secret("fetch")
        mid_push = self._read_secret("push")
        self.assertNotEqual(mid_fetch, old_fetch)
        for kind in ("fetch", "push"):
            raw = (self.root / "secrets" / (
                "center-%s.%s_secret" % (ACCOUNT, kind))).read_bytes()
            self.assertNotIn(old_fetch.encode("utf-8"), raw)

        # (b) Cặp xoay dở giữa 2 lần ghi vẫn dùng được: fetch đã là
        # mã mới, push vẫn là mã cũ — mỗi mã kiểm chứng độc lập nên
        # cặp (mới, cũ) vẫn đủ điều kiện dùng.
        self.assertEqual(mid_push, old_push)
        self.assertTrue(
            ui_store.center_secret_status(self.root, ACCOUNT)["has"])

        # (c) Xoay lại lần nữa cho cặp mới thứ hai (Q-V060-24: không
        # khôi phục mã cũ, xoay tiếp cặp mới).
        self.app._rotate_center_secrets(ACCOUNT)
        new_fetch = self._read_secret("fetch")
        new_push = self._read_secret("push")
        self.assertNotEqual(new_fetch, mid_fetch)
        self.assertNotEqual(new_push, mid_push)
        self.assertNotEqual(new_fetch, old_fetch)
        self.assertNotEqual(new_push, old_push)
        self.assertTrue(
            ui_store.center_secret_status(self.root, ACCOUNT)["has"])


if __name__ == "__main__":
    unittest.main()

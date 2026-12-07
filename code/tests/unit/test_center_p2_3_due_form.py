#!/usr/bin/env python3
"""Test P2-3 (phan bien 07/12/2026): form "Doi han" chet o viec
da-bao-xong + trung form doi han tren trang chi tiet viec.

Thiet ke sau sua:
- Trang chi tiet khong con form /due rieng ("Dat han"/"Doi han").
  Form "Sua viec" (/update) la form doi han duy nhat, voi o
  "Han xong" (id center-edit-due) dien san han hien co.
- Viec da-bao-xong khong co form doi han nao (ca /due lan "Sua
  viec") va khong co link "Doi han" o dong meta — doi han o
  trang thai nay luon loi 409 task_closed nen khong hien form chet.
- Link "Doi han" (khi viec con sua duoc) neo toi #center-edit-due.
- URL POST /due van luu dung (tuong thich nguoc: form cu,
  bookmark, API); GET tren URL UI redirect ve trang chi tiet,
  GET tren /api/.../due giu 405.

Render trong tien trinh (stdlib-only) + kiem handler qua
T3eUiFixture. Chay: python3 -m pytest tests/unit/test_center_p2_3_due_form.py
"""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.ui import ui_pages  # noqa: E402
from tests.unit.test_center_t3e import T3eUiFixture  # noqa: E402

NAMES = {"owner": "Chủ nhân", "muse-chinh": "Muse chính",
         "muse-phu": "Muse phụ"}
NOW = 2000000000
TZ = timezone(timedelta(hours=7))


def _task(**overrides):
    task = {"task_id": "t-0123456789ab",
            "title": "Việc thử", "body": "Nội dung việc thử.",
            "status": "dang-lam", "kind": "khac",
            "assigned_to": ["muse-phu"], "reported_by": [],
            "due_at": "2026-12-10T10:00:00+07:00",
            "seen_at": None, "history": []}
    task.update(overrides)
    return task


def _detail(task):
    return ui_pages.center_task_detail_html(
        task, [], NAMES, "csrf-test",
        [("muse-phu", "Muse phụ")], NOW)


def _future(days=5):
    return (datetime.now(TZ) + timedelta(days=days)
            ).strftime("%Y-%m-%dT%H:%M")


class TestDueFormRender(unittest.TestCase):
    """Render that: moi/da-nhan/dang-lam chi 1 form doi han;
    da-bao-xong khong co form doi han nao."""

    def test_dang_lam_with_due_single_due_form(self):
        html = _detail(_task(status="dang-lam"))
        self.assertEqual(html.count('name="due_at"'), 1)
        self.assertIn('id="center-edit-due"', html)
        self.assertIn('value="2026-12-10T10:00"', html)
        self.assertIn("Sửa việc", html)
        self.assertIn('href="#center-edit-due">Đổi hạn</a>', html)
        self.assertNotIn("/center/tasks/t-0123456789ab/due", html)
        self.assertNotIn("center-due-change", html)
        self.assertNotIn("Đổi hạn xong", html)
        self.assertNotIn("Lưu hạn mới", html)

    def test_moi_without_due_single_due_form(self):
        html = _detail(_task(status="moi", due_at=None))
        self.assertEqual(html.count('name="due_at"'), 1)
        self.assertIn('id="center-edit-due"', html)
        self.assertIn("Hạn xong", html)
        self.assertNotIn("/center/tasks/t-0123456789ab/due", html)
        self.assertNotIn("Đặt hạn", html)
        self.assertNotIn("center-due-set", html)

    def test_da_nhan_with_due_single_due_form(self):
        html = _detail(_task(status="da-nhan"))
        self.assertEqual(html.count('name="due_at"'), 1)
        self.assertIn('href="#center-edit-due">Đổi hạn</a>', html)
        self.assertNotIn("/center/tasks/t-0123456789ab/due", html)

    def test_da_bao_xong_with_due_no_due_form(self):
        html = _detail(_task(status="da-bao-xong"))
        self.assertEqual(html.count('name="due_at"'), 0)
        self.assertNotIn("center-edit-due", html)
        self.assertNotIn("/center/tasks/t-0123456789ab/due", html)
        self.assertNotIn("Đổi hạn", html)
        self.assertNotIn("Sửa việc", html)
        self.assertNotIn("Đặt hạn", html)
        # Form tra lai van con (doi han chi mo lai sau khi tra ve).
        self.assertIn('id="center-note-return"', html)

    def test_da_bao_xong_without_due_no_due_form(self):
        html = _detail(_task(status="da-bao-xong", due_at=None))
        self.assertEqual(html.count('name="due_at"'), 0)
        self.assertNotIn("/center/tasks/t-0123456789ab/due", html)
        self.assertNotIn("Đặt hạn", html)

    def test_terminal_statuses_no_due_form(self):
        for status in ("da-xac-nhan", "huy"):
            html = _detail(_task(status=status))
            self.assertEqual(html.count('name="due_at"'), 0, status)
            self.assertNotIn("Đổi hạn", html, status)
        html = _detail(_task(status="da-xoa"))
        self.assertEqual(html.count('name="due_at"'), 0)
        self.assertNotIn("Đổi hạn", html)
        self.assertIn("Khôi phục việc", html)


class TestDueFormHandlers(T3eUiFixture):
    """Handler: doi han qua form "Sua viec" con lai luu dung;
    POST /due cu van luu dung; GET /due UI redirect."""

    def _to_da_bao_xong(self, task_id):
        self.center.change_status(task_id, "da-nhan", "muse-phu",
                                  "assigned_to", None, "p23-1")
        self.center.change_status(task_id, "dang-lam", "muse-phu",
                                  "assigned_to", None, "p23-2")
        self.center.change_status(task_id, "da-bao-xong", "muse-phu",
                                  "assigned_to", None, "p23-3")

    def test_update_form_changes_due(self):
        task_id = self.create_task()
        new_due = _future(7)
        resp = self.post("/center/tasks/%s/update" % task_id, {
            "title": "Việc thử", "body": "Nội dung việc thử.",
            "due_at": new_due, "note": ""})
        self.assertEqual(resp.status, 302, resp.body[:300])
        self.assertTrue(
            self.center.get_task(task_id)["due_at"].startswith(new_due))

    def test_update_form_sets_due_when_none(self):
        # Viec tu tag chua co han (due_at None): dat han qua form
        # "Sua viec" — truong hop form /due "Dat han" cu phu trach.
        self.center.append_message(
            "owner", "hoi", None, None,
            "@muse-phu làm giúp.", msg_id="m-000000000024",
            client_key="ck-p23-tag")
        task = self.center.get_task_by_source("m-000000000024")
        self.assertIsNone(task["due_at"])
        new_due = _future(3)
        resp = self.post("/center/tasks/%s/update" % task["task_id"], {
            "title": task["title"], "body": task["body"],
            "due_at": new_due, "note": ""})
        self.assertEqual(resp.status, 302, resp.body[:300])
        self.assertTrue(
            self.center.get_task(task["task_id"])["due_at"]
            .startswith(new_due))

    def test_post_due_backcompat_still_saves(self):
        task_id = self.create_task()
        new_due = _future(6)
        resp = self.post("/center/tasks/%s/due" % task_id,
                         {"due_at": new_due})
        self.assertEqual(resp.status, 302, resp.body[:300])
        self.assertTrue(
            self.center.get_task(task_id)["due_at"].startswith(new_due))

    def test_update_blocked_at_da_bao_xong_like_due(self):
        task_id = self.create_task()
        self._to_da_bao_xong(task_id)
        resp = self.post("/center/tasks/%s/update" % task_id, {
            "title": "Việc thử", "body": "Nội dung việc thử.",
            "due_at": _future(6), "note": ""})
        self.assertEqual(resp.status, 400, resp.body[:300])
        self.assertIn("trả về Đang làm",
                      resp.body.decode(errors="replace"))

    def test_get_due_ui_redirects_to_detail(self):
        task_id = self.create_task()
        resp = self.get("/center/tasks/%s/due" % task_id)
        self.assertEqual(resp.status, 302, resp.body[:300])
        self.assertEqual(
            resp.headers["Location"],
            "/center/tasks/%s#center-edit-due" % task_id)

    def test_get_due_ui_redirects_without_anchor_at_da_bao_xong(self):
        task_id = self.create_task()
        self._to_da_bao_xong(task_id)
        resp = self.get("/center/tasks/%s/due" % task_id)
        self.assertEqual(resp.status, 302, resp.body[:300])
        self.assertEqual(resp.headers["Location"],
                         "/center/tasks/%s" % task_id)

    def test_get_due_api_still_405(self):
        task_id = self.create_task()
        resp = self.get("/api/tasks/%s/due" % task_id)
        self.assertEqual(resp.status, 405, resp.body[:300])


if __name__ == "__main__":
    unittest.main()

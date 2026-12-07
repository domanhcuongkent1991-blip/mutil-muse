#!/usr/bin/env python3
"""Test module Toa soan (06/12/2026): suy trang thai, khoa FINAL,
bao ve du lieu, bieu mau Y tuong moi. unittest, chi thu vien chuan.
"""

import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from pc.center import center_store as store_mod
from pc.center import toa_soan_reader as reader

DUE = "2027-01-01T10:00:00+07:00"
SLUG = "nguoi-giu-den"
TITLE = "Người giữ đèn ở bến sông"
CHAPTER_TEXT = "Người giữ đèn ở bến sông\n\nChương một.\n\nĐèn sáng."


def _accounts(root):
    (root / "ui-config").mkdir(parents=True, exist_ok=True)
    account_names = (
        "muse-chinh", "muse-1996", "muse-1992-a",
        "muse-buikhatnhu", "muse-phu", "muse-ba")
    data = {"accounts": {
        name: {"display_name": name, "center_participating": True}
        for name in account_names}}
    (root / "ui-config" / "accounts.json").write_text(
        json.dumps(data), encoding="utf-8")
    (root / "secrets").mkdir(parents=True, exist_ok=True)
    for name in account_names:
        (root / "secrets" / ("center-%s.fetch_secret" % name)).write_text(
            "TEST-FAKE-FETCH-%s\n" % name)
        (root / "secrets" / ("center-%s.push_secret" % name)).write_text(
            "TEST-FAKE-PUSH-%s\n" % name)


class ToaSoanFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        _accounts(self.root)
        self.store = store_mod.CenterStore(self.root)
        self.counter = 0

    def _key(self):
        self.counter += 1
        return "ck-%d" % self.counter

    def _task(self, caller, title, body, assigned, leader=None,
              parent=None):
        task, _dup = self.store.create_task(
            caller, title, body, "viet", assigned, DUE, self._key(),
            leader_account=leader, parent_task_id=parent)
        return task

    def _status(self, task, status, caller, role):
        self.store.change_status(task["task_id"], status, caller,
                                 role, "", self._key())

    def _confirm(self, task, caller="muse-chinh"):
        assignee = task["assigned_to"][0]
        self._status(task, "da-nhan", assignee, "assigned_to")
        self._status(task, "dang-lam", assignee, "assigned_to")
        self._status(task, "da-bao-xong", assignee, "assigned_to")
        self._status(task, "da-xac-nhan", caller, "assigned_from")

    def _attach(self, account, task_id, file_name, text):
        self.counter += 1
        meta = self.store.save_file(account, file_name,
                                    text.encode("utf-8"))
        self.store.append_message(
            account, "hoi", None, task_id,
            "Đính kèm %s" % file_name, "m-%012x" % self.counter,
            file_id=meta["file_id"])
        return meta

    def _story(self, confirm_chapter=True, ledger=True):
        parent = self._task(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", ["muse-chinh"],
            leader="muse-chinh")
        outline = self._task(
            "muse-chinh", "TOASOAN %s GIAN-KHUNG" % SLUG, "Khung",
            ["muse-phu"], parent=parent["task_id"])
        self._confirm(outline)
        gate_a = self._task(
            "owner", "TOASOAN %s CONG-A" % SLUG, "Duyệt khung",
            ["muse-chinh"])
        self._status(gate_a, "da-nhan", "muse-chinh", "assigned_to")
        self._status(gate_a, "dang-lam", "muse-chinh", "assigned_to")
        self._status(gate_a, "da-bao-xong", "muse-chinh",
                     "assigned_to")
        self._status(gate_a, "da-xac-nhan", "owner", "owner")
        chapter = self._task(
            "muse-chinh", "TOASOAN %s C001 VIET" % SLUG, "Viết",
            ["muse-phu"], parent=parent["task_id"])
        self._attach("muse-phu", chapter["task_id"],
                     "%s-chuong-001_v1_nhap.md" % SLUG, CHAPTER_TEXT)
        check = self._task(
            "muse-chinh", "TOASOAN %s KIEM-LO-C001-C001" % SLUG,
            "Kiểm lô", ["muse-ba"], parent=parent["task_id"])
        self.counter += 1
        self.store.append_message(
            "muse-ba", "hoi", None, check["task_id"],
            "KET-QUA-KIEM: DAT", "m-%012x" % self.counter)
        final = self._attach("muse-chinh", chapter["task_id"],
                             "%s-chuong-001_FINAL.md" % SLUG,
                             CHAPTER_TEXT)
        if confirm_chapter:
            self._confirm(chapter)
            self._confirm(check)
        if ledger:
            sha = hashlib.sha256(
                CHAPTER_TEXT.encode("utf-8")).hexdigest()
            self._attach(
                "muse-chinh", parent["task_id"],
                "%s-MA-BAM-FINAL.md" % SLUG,
                "CHUONG 001 | %s | %s | %s | 2026-12-06T22:00:00+07:00"
                " | muse-chinh"
                % (final["file_id"], final["file_name"], sha))
        return parent, chapter, final

    def _detail(self):
        return reader.build_story_view(
            self.store.toa_soan_snapshot(), SLUG)

    @staticmethod
    def _select_html(html, field):
        marker = 'id="ts-%s"' % field
        return html.split(marker, 1)[1].split("</select>", 1)[0]

    def test_recognition_and_lock(self):
        self._story()
        detail = self._detail()
        self.assertEqual(detail["title"], TITLE)
        self.assertEqual(detail["total"], 2)
        self.assertEqual(detail["gates"]["A"]["state"], "da-duyet")
        chapter = detail["chapters"][0]
        self.assertTrue(chapter["locked"], chapter["missing_conditions"])
        self.assertEqual(chapter["status_label"], "Đã khóa")
        self.assertEqual(detail["chapters"][1]["status_key"],
                         "chua-bat-dau")

    def test_missing_ledger_not_locked(self):
        self._story(ledger=False)
        chapter = self._detail()["chapters"][0]
        self.assertFalse(chapter["locked"])
        self.assertEqual(chapter["status_key"], "co-final-chua-khoa")

    def test_locked_final_delete_blocked_every_path(self):
        _p, _c, final = self._story()
        with self.assertRaises(store_mod.CenterError) as ctx:
            self.store.delete_file_owner(final["file_id"])
        self.assertEqual(ctx.exception.error, "final_locked")
        result = self.store.delete_files_owner([final["file_id"]])
        self.assertEqual(result["locked"], [final["file_id"]])
        snapshot = self.store.toa_soan_snapshot()
        seq = next(m["seq"] for m in snapshot["messages"]
                   if m.get("file_id") == final["file_id"])
        with self.assertRaises(store_mod.CenterError) as ctx:
            self.store.delete_message(seq)
        self.assertEqual(ctx.exception.error, "final_locked_message")

    def test_archive_and_reset_protection(self):
        parent, _c, _f = self._story()
        result = self.store.archive_terminal_tasks()
        self.assertGreaterEqual(result["tasks_kept_story"], 1)
        self.assertIsNotNone(self.store.get_task(parent["task_id"]))
        self._status(parent, "da-nhan", "muse-chinh", "assigned_to")
        self._status(parent, "dang-lam", "muse-chinh", "assigned_to")
        self._status(parent, "da-bao-xong", "muse-chinh",
                     "assigned_to")
        self._status(parent, "da-xac-nhan", "owner", "owner")
        with self.assertRaises(store_mod.CenterError) as ctx:
            self.store.reset_messages_and_files()
        self.assertEqual(ctx.exception.error, "story_data_protected")

    def test_prune_keeps_story_files(self):
        _p, _c, final = self._story()
        from datetime import datetime, timezone
        self.store.prune(now=datetime(2028, 1, 1,
                                      tzinfo=timezone.utc))
        meta = self.store.get_file_meta(final["file_id"])
        self.assertIsNotNone(meta)
        self.assertFalse(meta.get("deleted"))

    def test_slugify_vietnamese(self):
        self.assertEqual(reader.slugify(TITLE),
                         "nguoi-giu-den-o-ben-song")
        self.assertEqual(reader.slugify("Đêm ở Đà Nẵng"),
                         "dem-o-da-nang")
        self.assertEqual(reader.slugify("!!!"), "truyen")

    def test_split_brief_brief_first(self):
        # Huong da chot (ban va 1.3.1, M1): brief DAU file, truyen
        # SAU dong phan cach. Mau lay theo cau truc file nhap that
        # chuong-001_v1_nhap.md cua truyen thu "Nguoi giu den".
        brief = ("BRIEF CHUONG 001\nPhai giu:\n- Thao mo tiem ngay "
                 "dau (HL-01)\nPhai tranh:\n- Khong co khach (HL-03)")
        story = "Buoi sang dau tien, Thao mo canh cua go.\n\nDen sang."
        text = "%s\n%s\n%s" % (brief, reader.BRIEF_MARKER, story)
        story_out, brief_out = reader.split_brief(text)
        self.assertEqual(story_out, story)
        self.assertEqual(brief_out, brief)
        self.assertNotIn("Phai giu", story_out)
        self.assertNotIn("Buoi sang", brief_out)

    def test_split_brief_no_marker(self):
        story, brief = reader.split_brief(CHAPTER_TEXT)
        self.assertEqual(story, CHAPTER_TEXT)
        self.assertIsNone(brief)

    def test_split_brief_only_brief(self):
        brief = "BRIEF CHUONG 001\nPhai giu:\n- Thao mo tiem"
        text = "%s\n%s" % (brief, reader.BRIEF_MARKER)
        story, brief_out = reader.split_brief(text)
        self.assertEqual(story, "")
        self.assertEqual(brief_out, brief)

    def test_split_brief_marker_first_empty_brief(self):
        story = "Buoi sang dau tien, Thao mo canh cua go."
        text = "%s\n%s" % (reader.BRIEF_MARKER, story)
        story_out, brief_out = reader.split_brief(text)
        self.assertEqual(story_out, story)
        self.assertEqual(brief_out, "")

    def test_split_brief_old_direction_not_swapped(self):
        # File viet theo huong CU (truyen truoc, brief sau) KHONG
        # duoc tu dao nguoc: quy tac moi doc phan truoc dong phan
        # cach la brief. File cu phai viet lai, khong tu sua ngam.
        text = ("Truyen cu viet truoc.\n%s\nBRIEF CU\nPhai giu: x"
                % reader.BRIEF_MARKER)
        story, brief = reader.split_brief(text)
        self.assertEqual(brief, "Truyen cu viet truoc.")
        self.assertEqual(story, "BRIEF CU\nPhai giu: x")

    def test_lock_condition_6_brief_first_draft(self):
        # Dieu kien khoa 6: FINAL (chi truyen, khong brief) khop
        # ban nhap da kiem sau khi tach brief huong moi. Voi code
        # cu (huong nguoc) thi ban nhap bi doc thanh brief nen
        # dieu kien 6 rot va chuong khong khoa duoc.
        brief = "BRIEF CHUONG 001\nPhai giu:\n- Thao mo tiem"
        story = "Buoi sang dau tien, Thao mo canh cua go."
        parent = self._task(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", ["muse-chinh"],
            leader="muse-chinh")
        outline = self._task(
            "muse-chinh", "TOASOAN %s GIAN-KHUNG" % SLUG, "Khung",
            ["muse-phu"], parent=parent["task_id"])
        self._confirm(outline)
        gate_a = self._task(
            "owner", "TOASOAN %s CONG-A" % SLUG, "Duyệt khung",
            ["muse-chinh"])
        self._status(gate_a, "da-nhan", "muse-chinh", "assigned_to")
        self._status(gate_a, "dang-lam", "muse-chinh", "assigned_to")
        self._status(gate_a, "da-bao-xong", "muse-chinh",
                     "assigned_to")
        self._status(gate_a, "da-xac-nhan", "owner", "owner")
        chapter = self._task(
            "muse-chinh", "TOASOAN %s C001 VIET" % SLUG, "Viết",
            ["muse-phu"], parent=parent["task_id"])
        draft = self._attach(
            "muse-phu", chapter["task_id"],
            "%s-chuong-001_v1_nhap.md" % SLUG,
            "%s\n%s\n%s" % (brief, reader.BRIEF_MARKER, story))
        check = self._task(
            "muse-chinh", "TOASOAN %s KIEM-LO-C001-C001" % SLUG,
            "Kiểm lô", ["muse-ba"], parent=parent["task_id"])
        self.counter += 1
        self.store.append_message(
            "muse-ba", "hoi", None, check["task_id"],
            "KET-QUA-KIEM: DAT", "m-%012x" % self.counter)
        final = self._attach("muse-chinh", chapter["task_id"],
                             "%s-chuong-001_FINAL.md" % SLUG, story)
        self._confirm(chapter)
        self._confirm(check)
        sha = hashlib.sha256(story.encode("utf-8")).hexdigest()
        self._attach(
            "muse-chinh", parent["task_id"],
            "%s-MA-BAM-FINAL.md" % SLUG,
            "CHUONG 001 | %s | %s | %s | 2026-12-06T22:00:00+07:00"
            " | muse-chinh"
            % (final["file_id"], final["file_name"], sha))
        content = reader.chapter_content(
            self.store.toa_soan_snapshot(), SLUG, 1)
        _view, chapter_view, _chosen, story_text, brief_text = content
        # Mac dinh mo ban FINAL chinh thuc: chi truyen, khong brief.
        self.assertEqual(story_text, story)
        self.assertIsNone(brief_text)
        # Mo rieng ban nhap: truyen tach dung, brief tach rieng.
        content = reader.chapter_content(
            self.store.toa_soan_snapshot(), SLUG, 1,
            file_id=draft["file_id"])
        _view, _cv, _chosen, story_text, brief_text = content
        self.assertEqual(story_text, story)
        self.assertEqual(brief_text, brief)
        chapter = self._detail()["chapters"][0]
        self.assertTrue(chapter["locked"],
                        chapter["missing_conditions"])
        self.assertEqual(chapter["status_label"], "Đã khóa")

    def test_pages_render(self):
        from pc.ui import ui_toa_soan_pages
        self._story()
        snapshot = self.store.toa_soan_snapshot()
        data = reader.list_stories(snapshot)
        list_html = ui_toa_soan_pages.list_page_html(
            data, "csrf", {}, toa_soan_waiting=0)
        self.assertIn(TITLE, list_html)
        self.assertIn("Ý tưởng mới", list_html)
        detail = reader.build_story_view(snapshot, SLUG)
        detail_html = ui_toa_soan_pages.detail_page_html(
            detail, "csrf", {}, toa_soan_waiting=0)
        self.assertIn("Cổng A", detail_html)
        self.assertIn("Đã khóa", detail_html)
        content = reader.chapter_content(snapshot, SLUG, 1)
        view, chapter, chosen, story_text, brief_text = content
        chapter_html = ui_toa_soan_pages.chapter_page_html(
            view, chapter, chosen, story_text, brief_text,
            "csrf", {}, toa_soan_waiting=0)
        self.assertIn("Đèn sáng", chapter_html)
        form_html = ui_toa_soan_pages.form_page_html(
            [("muse-chinh", "Muse chinh")], "csrf",
            dedupe_token="tok")
        self.assertIn("Tạo yêu cầu viết", form_html)

    def test_form_defaults_follow_approved_roles(self):
        from pc.ui import ui_app
        app = ui_app.UiApp(self.root)
        response = app._handle_toa_soan_form(
            ui_app.Request("GET", "/toa-soan/y-tuong-moi"),
            {"csrf_token": "csrf-test"})
        self.assertEqual(response.status, 200)
        html = response.body.decode("utf-8")
        self.assertIn(
            '<option value="muse-chinh" selected>',
            self._select_html(html, "leader"))
        self.assertIn(
            '<option value="muse-1996" selected>',
            self._select_html(html, "outline"))
        self.assertIn(
            '<option value="muse-1992-a" selected>',
            self._select_html(html, "writer"))
        self.assertIn(
            '<option value="muse-buikhatnhu" selected>',
            self._select_html(html, "checker"))

        accounts_path = self.root / "ui-config" / "accounts.json"
        data = json.loads(accounts_path.read_text(encoding="utf-8"))
        del data["accounts"]["muse-1992-a"]
        accounts_path.write_text(json.dumps(data), encoding="utf-8")
        response = app._handle_toa_soan_form(
            ui_app.Request("GET", "/toa-soan/y-tuong-moi"),
            {"csrf_token": "csrf-test"})
        html = response.body.decode("utf-8")
        writer_html = self._select_html(html, "writer")
        self.assertIn('<option value="" selected>', writer_html)
        self.assertNotIn("muse-1992-a", writer_html)

    def test_waiting_gate_label_and_vietnamese_dates(self):
        from pc.ui import ui_toa_soan_pages
        self._story()
        gate_b = self._task(
            "owner", "TOASOAN %s CONG-B" % SLUG, "Duyệt pilot",
            ["muse-chinh"])
        self._status(gate_b, "da-nhan", "muse-chinh", "assigned_to")
        self._status(gate_b, "dang-lam", "muse-chinh", "assigned_to")
        self._status(gate_b, "da-bao-xong", "muse-chinh",
                     "assigned_to")
        snapshot = self.store.toa_soan_snapshot()
        data = reader.list_stories(snapshot)
        self.assertEqual(
            data["stories"][0]["gates"]["B"]["state"], "cho-chu-nhan")
        list_html = ui_toa_soan_pages.list_page_html(
            data, "csrf", {}, toa_soan_waiting=1)
        self.assertIn("Đang chờ chủ nhân duyệt", list_html)
        self.assertNotIn("Đang giữ việc: —", list_html)

        detail = reader.build_story_view(snapshot, SLUG)
        detail_html = ui_toa_soan_pages.detail_page_html(
            detail, "csrf", {}, toa_soan_waiting=1)
        self.assertIn("01/01/2027", detail_html)
        self.assertNotIn(DUE, detail_html)
        gate_at = detail["gates"]["B"]["at"]
        expected_gate_date = datetime.fromisoformat(gate_at).astimezone(
            timezone(timedelta(hours=7))).strftime("%d/%m/%Y")
        self.assertIn(expected_gate_date, detail_html)
        self.assertNotIn(gate_at, detail_html)

    def test_form_creates_parent_once_and_validates(self):
        from pc.ui import ui_app
        app = ui_app.UiApp(self.root)
        session = {"csrf_token": "csrf-test"}

        def post(values):
            form = {
                "csrf_token": "csrf-test",
                "dedupe_token": "dedupe-001",
                "title": TITLE,
                "idea": "Người giữ đèn cứu một chuyến đò.",
                "genre": "Truyện ngắn",
                "chapters": "10",
                "due": "2099-01-01",
                "leader": "muse-chinh",
                "outline": "muse-phu",
                "writer": "muse-phu",
                "checker": "muse-ba",
            }
            form.update(values)
            request = ui_app.Request(
                "POST", "/toa-soan/y-tuong-moi",
                headers={
                    "Content-Type":
                    "application/x-www-form-urlencoded"},
                body=urlencode(form).encode("utf-8"))
            return app._handle_toa_soan_form(request, session)

        # (Ban va 1.3.3, 07/12/2026) Gioi han ky thuat bieu mau Y tuong
        # moi nang tu 16 len 200 chuong: form HTML phai ghi max=200,
        # nhan 100 va 200 chuong, tu choi 201.
        from pc.ui import ui_toa_soan_pages
        form_html = ui_toa_soan_pages.form_page_html(
            [("muse-chinh", "Muse chinh")], "csrf",
            dedupe_token="tok")
        self.assertIn('max="200"', form_html)
        self.assertIn("tối đa 200", form_html)
        self.assertNotIn('max="16"', form_html)

        response = post({})
        self.assertEqual(response.status, 302)
        self.assertEqual(
            response.headers.get("Location"),
            "/toa-soan/nguoi-giu-den-o-ben-song")
        tasks = self.store.list_tasks()
        self.assertEqual(len(tasks), 1)
        task = next(iter(tasks.values()))
        self.assertEqual(task["leader_account"], "muse-chinh")
        self.assertIn("TONG-CHUONG: 10", task["body"])

        duplicate = post({})
        self.assertEqual(duplicate.status, 302)
        self.assertEqual(len(self.store.list_tasks()), 1)

        invalid = post({"chapters": "201", "dedupe_token": "dedupe-002"})
        self.assertEqual(invalid.status, 400)
        self.assertEqual(len(self.store.list_tasks()), 1)

        hundred = post({"title": "Truyện dài trăm chương",
                        "chapters": "100", "dedupe_token": "dedupe-004"})
        self.assertEqual(hundred.status, 302)
        self.assertEqual(
            hundred.headers.get("Location"),
            "/toa-soan/truyen-dai-tram-chuong")
        self.assertEqual(len(self.store.list_tasks()), 2)
        task100 = [t for t in self.store.list_tasks().values()
                   if t["title"].startswith(
                       "TOASOAN truyen-dai-tram-chuong")][0]
        self.assertIn("TONG-CHUONG: 100", task100["body"])

        two_hundred = post({"title": "Truyện dài hai trăm chương",
                            "chapters": "200",
                            "dedupe_token": "dedupe-005"})
        self.assertEqual(two_hundred.status, 302)
        self.assertEqual(
            two_hundred.headers.get("Location"),
            "/toa-soan/truyen-dai-hai-tram-chuong")
        self.assertEqual(len(self.store.list_tasks()), 3)
        task200 = [t for t in self.store.list_tasks().values()
                   if t["title"].startswith(
                       "TOASOAN truyen-dai-hai-tram-chuong")][0]
        self.assertIn("TONG-CHUONG: 200", task200["body"])

        duplicate_slug = post({"dedupe_token": "dedupe-003"})
        self.assertEqual(duplicate_slug.status, 400)
        self.assertEqual(len(self.store.list_tasks()), 3)

    def test_unrecognized_and_waiting_gates(self):
        parent = self._task("owner", "TOASOAN sai-cach", "x",
                            ["muse-chinh"], leader="muse-chinh")
        self._task("muse-chinh", "TOASOAN %s CONG-B" % SLUG, "x",
                   ["owner"], parent=parent["task_id"])
        data = reader.list_stories(self.store.toa_soan_snapshot())
        self.assertEqual(len(data["stories"]), 0)
        self.assertTrue(data["unrecognized"])
        self.assertEqual(self.store.toa_soan_waiting_gates(), 0)


if __name__ == "__main__":
    unittest.main()

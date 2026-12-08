#!/usr/bin/env python3
"""Test cum P3 dot phan bien 2 (08/12/2026) — F7..F11, thiet ke
xoa-mem-truyen-08-12 Phu luc P3 (§15):

- F7: POST /xoa bi chan FINAL hien ly do rieng theo tung truong
  hop (gate_c / final_in_ledger / final_attachment) o ca store
  (detail.lock_reason) va handler UI.
- F8: form Y tuong moi map rieng client_key_conflict.
- F9: registry hong -> _toa_soan_waiting() tra None (an huy hieu
  "Cong cho", khong hien 0); khoi phuc registry thi hien lai.
- F10: trang xac nhan xoa dem du ca viec dat ten sai / cong sai
  nguoi nhan trong unrecognized (khong dem trung).
- F11: nut "Go khoi danh sach" co trang xac nhan rieng (GET) +
  POST yeu cau tick checkbox.

unittest, stdlib-only. Khong secret that.
"""

import hashlib
import json
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))
sys.path.insert(0, str(REPO_ROOT))

from pc.center import center_store as store_mod  # noqa: E402
from pc.center import toa_soan_reader as reader  # noqa: E402
from pc.ui import ui_app, ui_auth  # noqa: E402

DUE_FUT = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
SLUG = "nguoi-giu-den"
TITLE = "Người giữ đèn ở bến sông"
CHAPTER_TEXT = "Người giữ đèn ở bến sông\n\nChương một.\n\nĐèn sáng."
PASSWORD = "test-ui-pass"


def _future(days=2):
    return (datetime.now(timezone.utc)
            + timedelta(days=days)).isoformat()


def _accounts(root, names=("muse-chinh", "muse-phu", "muse-1996",
                           "muse-1992-a", "muse-buikhatnhu", "muse-ba")):
    (root / "ui-config").mkdir(parents=True, exist_ok=True)
    data = {"accounts": {
        name: {"display_name": name, "center_participating": True}
        for name in names}}
    (root / "ui-config" / "accounts.json").write_text(
        json.dumps(data), encoding="utf-8")
    (root / "secrets").mkdir(parents=True, exist_ok=True)
    for name in names:
        (root / "secrets" / ("center-%s.fetch_secret" % name)).write_text(
            "TEST-FAKE-FETCH-%s\n" % name.upper())
        (root / "secrets" / ("center-%s.push_secret" % name)).write_text(
            "TEST-FAKE-PUSH-%s\n" % name.upper())


class StoreFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        _accounts(self.root)
        self.store = store_mod.CenterStore(self.root)
        self.counter = 0

    def _key(self):
        self.counter += 1
        return "ck-p3-%d" % self.counter

    def _err(self, fn):
        with self.assertRaises(store_mod.CenterError) as ctx:
            fn()
        return ctx.exception


class _StoryHelper:
    """Dung chung cach dung truyen Toa soan (theo
    test_center_xoa_mem_truyen_1_5_0.py)."""

    def _key(self):
        self.counter += 1
        return "ck-p3-%d" % self.counter

    def _task2(self, caller, title, body, assigned, leader=None,
               parent=None):
        task, _dup = self.store.create_task(
            caller, title, body, "viet", assigned, DUE_FUT,
            self._key(), leader_account=leader,
            parent_task_id=parent)
        return task

    def _status2(self, task, status, caller, role):
        self.store.change_status(task["task_id"], status, caller,
                                 role, "", self._key())

    def _attach2(self, account, task_id, file_name, text):
        self.counter += 1
        meta = self.store.save_file(account, file_name,
                                    text.encode("utf-8"))
        self.store.append_message(
            account, "hoi", None, task_id, "Đính kèm %s" % file_name,
            "m-%012x" % self.counter, file_id=meta["file_id"])
        return meta

    def _attach_existing(self, account, task_id, file_id, file_name):
        """Gan file da co (cung file_id) vao mot viec khac."""
        self.counter += 1
        self.store.append_message(
            account, "hoi", None, task_id, "Đính kèm %s" % file_name,
            "m-%012x" % self.counter, file_id=file_id)

    def _gate(self, code, slug=SLUG):
        gate = self._task2("owner", "TOASOAN %s CONG-%s" % (slug, code),
                           "Duyệt", ["muse-chinh"])
        self._status2(gate, "da-nhan", "muse-chinh", "assigned_to")
        self._status2(gate, "dang-lam", "muse-chinh", "assigned_to")
        self._status2(gate, "da-bao-xong", "muse-chinh", "assigned_to")
        self._status2(gate, "da-xac-nhan", "owner", "owner")
        return gate

    def _ledger_text(self, final):
        sha = hashlib.sha256(
            CHAPTER_TEXT.encode("utf-8")).hexdigest()
        return ("CHUONG 001 | %s | %s | %s | 2026-12-06T22:00:00+07:00"
                " | muse-chinh"
                % (final["file_id"], final["file_name"], sha))

    def _story(self, slug=SLUG, ledger=True, gates=()):
        parent = self._task2(
            "owner", "TOASOAN %s | %s" % (slug, TITLE),
            "TONG-CHUONG: 2", ["muse-chinh"], leader="muse-chinh")
        chapter = self._task2(
            "muse-chinh", "TOASOAN %s C001 VIET" % slug, "Viết",
            ["muse-phu"], parent=parent["task_id"])
        self._attach2("muse-phu", chapter["task_id"],
                      "%s-chuong-001_v1_nhap.md" % slug, CHAPTER_TEXT)
        final = self._attach2("muse-chinh", chapter["task_id"],
                              "%s-chuong-001_FINAL.md" % slug,
                              CHAPTER_TEXT)
        for code in gates:
            self._gate(code, slug)
        if ledger:
            self._attach2(
                "muse-chinh", parent["task_id"],
                "%s-MA-BAM-FINAL.md" % slug,
                self._ledger_text(final))
        return parent, chapter, final

    def _delete_story(self, slug=SLUG, reason="truyen thu, xoa",
                      key="ck-p3-del-1"):
        return self.store.delete_story(slug, "owner", "owner",
                                       reason, client_key=key)


class UiFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "secrets").mkdir()
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "ui-config").mkdir()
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
                             "center_participating": True},
                "muse-1996": {"display_name": "Muse 1996",
                             "center_participating": True},
                "muse-1992-a": {"display_name": "Muse 1992a",
                             "center_participating": True},
                "muse-buikhatnhu": {"display_name": "Muse BKHN",
                             "center_participating": True},
                "muse-phu": {"display_name": "Muse phụ",
                             "center_participating": True}}}),
            encoding="utf-8")
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.root / "ui-config" / "password.hash").write_text(
            hashed + "\n", encoding="utf-8")
        for name in ("muse-chinh", "muse-1996", "muse-1992-a",
                     "muse-buikhatnhu", "muse-phu"):
            (self.root / "secrets" / ("center-%s.fetch_secret" % name)
             ).write_text("TEST-FAKE-FETCH-%s\n" % name.upper())
            (self.root / "secrets" / ("center-%s.push_secret" % name)
             ).write_text("TEST-FAKE-PUSH-%s\n" % name.upper())
        self.app = ui_app.UiApp(
            self.root,
            unit_runner=lambda a, b: (0, ""),
            unit_status_fn=lambda bot_id: "active",
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: ["log ok"],
            verify_fn=lambda p, u, t: (True, {"id": "1", "name": "Bot"}),
            gateway_status_fn=lambda: "active")
        self.store = store_mod.CenterStore(self.root)
        self.counter = 0

    def _key(self):
        self.counter += 1
        return "ck-p3-ui-%d" % self.counter

    def request(self, method, path, form=None, headers=None, query=None,
                client_ip="127.0.0.1"):
        body = b""
        hdrs = dict(headers or {})
        if form is not None:
            body = urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        return ui_app.Request(method, path, query=query or {},
                              headers=hdrs, body=body, client_ip=client_ip)

    def login(self):
        resp = self.app.handle(self.request("GET", "/login"))
        csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
                         resp.body).group(1).decode()
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login",
            form={"password": PASSWORD, "login_csrf": csrf},
            headers={"Cookie": cookie}))
        self.assertEqual(resp.status, 302, resp.body[:200])
        session_cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "GET", "/", headers={"Cookie": session_cookie}))
        csrf_token = re.search(
            rb'name="csrf_token" value="([^"]+)"',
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


# ---------------------------------------------------------------- F7
class TestF7LockReason(StoreFixture, _StoryHelper):
    def test_gate_c_lock_reason(self):
        self._story(ledger=False, gates=("A", "B", "C"))
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "owner", "owner", "ly do", client_key="ck-f7a"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        self.assertEqual(exc.detail.get("lock_reason"), "gate_c")

    def test_final_in_ledger_lock_reason(self):
        self._story(ledger=True)
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "owner", "owner", "ly do", client_key="ck-f7b"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        self.assertEqual(exc.detail.get("lock_reason"),
                         "final_in_ledger")

    def test_final_attachment_lock_reason(self):
        # Truyen A co FINAL trong so hop le (file F bi khoa toan
        # cuc); truyen B khong co so, khong qua cong C, nhung viec
        # me B dinh kem dung file F -> chan vi final_attachment.
        _pa, _ca, final_a = self._story(slug="truyen-a", ledger=True)
        parent_b, _cb, _fb = self._story(slug="truyen-b", ledger=False)
        self._attach_existing("muse-chinh", parent_b["task_id"],
                              final_a["file_id"],
                              final_a["file_name"])
        view_b = reader.build_story_view(
            self.store.toa_soan_snapshot(), "truyen-b")
        self.assertEqual(view_b["delete_block_reason"],
                         "final_attachment")
        exc = self._err(lambda: self.store.delete_story(
            "truyen-b", "owner", "owner", "ly do",
            client_key="ck-f7c"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        self.assertEqual(exc.detail.get("lock_reason"),
                         "final_attachment")

    def test_delete_task_lock_reason_also_specific(self):
        # Ham khoa dung chung: delete_task cung nhan ly do rieng
        # (ma loi khong doi). Dung viec chuong (la, khong co con
        # live) de toi duoc kiem FINAL.
        _parent, chapter, _final = self._story(ledger=True)
        exc = self._err(lambda: self.store.delete_task(
            chapter["task_id"], "owner", "owner", "ly do",
            client_key="ck-f7d"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        self.assertEqual(exc.detail.get("lock_reason"),
                         "final_in_ledger")


class TestF7PostXoaMessage(UiFixture, _StoryHelper):
    def _post_xoa(self, cookie, csrf):
        return self.post("/toa-soan/%s/xoa" % SLUG, cookie, csrf,
                         {"reason": "xoa thu", "confirm": "yes"})

    def test_post_xoa_gate_c_message(self):
        self._story(ledger=False, gates=("A", "B", "C"))
        cookie, csrf = self.login()
        resp = self._post_xoa(cookie, csrf)
        body = resp.body.decode("utf-8")
        self.assertEqual(resp.status, 403)
        self.assertIn("Truyện đã qua cổng C nên không xóa được.", body)
        self.assertNotIn("bản FINAL", body)

    def test_post_xoa_final_in_ledger_message(self):
        self._story(ledger=True)
        cookie, csrf = self.login()
        resp = self._post_xoa(cookie, csrf)
        body = resp.body.decode("utf-8")
        self.assertEqual(resp.status, 403)
        self.assertIn("Truyện đã có bản FINAL trong sổ mã băm nên "
                      "không xóa được.", body)
        self.assertNotIn("qua cổng C", body)

    def test_post_xoa_matches_get_confirm_message(self):
        # GET trang xac nhan va POST truc tiep hien cung cau ly do
        # (khong lech nhau nhu truoc F7).
        self._story(ledger=True)
        cookie, csrf = self.login()
        get_resp = self.get("/toa-soan/%s/xoa" % SLUG, cookie)
        post_resp = self._post_xoa(cookie, csrf)
        self.assertEqual(get_resp.status, 403)
        self.assertEqual(post_resp.status, 403)
        self.assertIn("Truyện đã có bản FINAL trong sổ mã băm nên "
                      "không xóa được.",
                      get_resp.body.decode("utf-8"))
        self.assertIn("Truyện đã có bản FINAL trong sổ mã băm nên "
                      "không xóa được.",
                      post_resp.body.decode("utf-8"))


# ---------------------------------------------------------------- F8
class TestF8FormClientKeyConflict(UiFixture, _StoryHelper):
    def _form(self, token, idea="Y tuong goc"):
        return {"title": "Người giữ đèn", "idea": idea,
                "genre": "Ngon tinh", "chapters": "10",
                "due": "2030-01-01", "leader": "muse-chinh",
                "outline": "muse-1996", "writer": "muse-1992-a",
                "checker": "muse-buikhatnhu",
                "dedupe_token": token}

    def test_same_token_different_content_message(self):
        cookie, csrf = self.login()
        resp = self.post("/toa-soan/y-tuong-moi", cookie, csrf,
                         self._form("tok-f8-aaa"))
        self.assertEqual(resp.status, 302, resp.body[:300])
        # Bam Back, sua noi dung, gui lai cung token.
        resp = self.post("/toa-soan/y-tuong-moi", cookie, csrf,
                         self._form("tok-f8-aaa",
                                    idea="Y tuong da sua"))
        body = resp.body.decode("utf-8")
        self.assertEqual(resp.status, 400)
        self.assertIn("Nội dung đã thay đổi sau lần gửi trước, tải "
                      "lại trang rồi gửi lại.", body)
        self.assertNotIn("Không tạo được việc, thử lại sau.", body)

    def test_same_token_same_content_is_duplicate(self):
        # Cung token + cung noi dung -> dedupe (ve trang chi tiet),
        # khong phai loi conflict.
        cookie, csrf = self.login()
        resp = self.post("/toa-soan/y-tuong-moi", cookie, csrf,
                         self._form("tok-f8-bbb"))
        self.assertEqual(resp.status, 302)
        resp = self.post("/toa-soan/y-tuong-moi", cookie, csrf,
                         self._form("tok-f8-bbb"))
        self.assertEqual(resp.status, 302)


# ---------------------------------------------------------------- F9
class TestF9WaitingBadge(UiFixture, _StoryHelper):
    def test_registry_broken_waiting_is_none(self):
        self._story(ledger=False)
        self._gate_waiting("A")
        self.assertEqual(self.app._toa_soan_waiting(), 1)
        (self.store.deleted_stories_path).write_text(
            "{json hong", encoding="utf-8")
        # Gia lap tien trinh moi sau khi registry hong (xoa cache
        # theo seq — sua file tay khong doi seq).
        self.app._toa_soan_waiting_cache = None
        self.assertIsNone(self.app._toa_soan_waiting())

    def test_registry_broken_dashboard_hides_badge(self):
        self._story(ledger=False)
        self._gate_waiting("A")
        cookie, csrf = self.login()
        (self.store.deleted_stories_path).write_text(
            "{json hong", encoding="utf-8")
        # Gia lap tien trinh moi sau khi registry hong: xoa cache
        # huy hieu (cache theo seq, sua file tay khong doi seq).
        self.app._toa_soan_waiting_cache = None
        resp = self.get("/", cookie)
        body = resp.body.decode("utf-8")
        # Khong co huy hieu so cong cho (khong hien 0); trang Toa
        # soan thi van 500 ro ly do (khong doi, §3.4).
        self.assertNotIn('<span class="badge">0</span>', body)
        resp = self.get("/toa-soan", cookie)
        self.assertEqual(resp.status, 500)
        self.assertIn("Không đọc được sổ truyện đã xóa",
                      resp.body.decode("utf-8"))

    def test_registry_restored_badge_returns_without_seq_change(self):
        # Khoi phuc registry tu ban sao khong doi seq -> huy hieu
        # phai hien lai ngay (None khong duoc cache).
        self._story(ledger=False)
        self._gate_waiting("A")
        (self.store.deleted_stories_path).write_text(
            "{json hong", encoding="utf-8")
        self.assertIsNone(self.app._toa_soan_waiting())
        (self.store.deleted_stories_path).write_text(
            "{}", encoding="utf-8")
        self.assertEqual(self.app._toa_soan_waiting(), 1)

    def _gate_waiting(self, code, slug=SLUG):
        gate = self._task2("owner", "TOASOAN %s CONG-%s" % (slug, code),
                           "Duyệt", ["muse-chinh"])
        self._status2(gate, "da-nhan", "muse-chinh", "assigned_to")
        self._status2(gate, "dang-lam", "muse-chinh", "assigned_to")
        self._status2(gate, "da-bao-xong", "muse-chinh", "assigned_to")
        return gate


# --------------------------------------------------------------- F10
class TestF10StoryStats(UiFixture, _StoryHelper):
    def _story_with_unrecognized(self):
        parent, chapter, _final = self._story(ledger=False)
        # Viec con dat ten sai: vua trong children vua trong
        # unrecognized (chi dem 1 lan).
        misnamed = self._task2(
            "muse-chinh", "LAM-LINH-TINH", "Viec linh tinh",
            ["muse-phu"], parent=parent["task_id"])
        # Viec cong CONG-A sai nguoi nhan (khong phai truong
        # nhom): chi trong unrecognized, khong gan duoc vao
        # gate_tasks.
        gate_bad = self._task2(
            "owner", "TOASOAN %s CONG-A" % SLUG, "Duyệt",
            ["muse-phu"])
        # Viec con thuoc truyen KHAC (tieu de khop slug khac):
        # khong duoc dem vao truyen nay.
        other = self._task2(
            "muse-chinh", "TOASOAN truyen-khac C002 VIET", "Viết",
            ["muse-phu"], parent=parent["task_id"])
        return parent, chapter, misnamed, gate_bad, other

    def test_stats_counts_unrecognized_once(self):
        parent, chapter, misnamed, gate_bad, other = \
            self._story_with_unrecognized()
        snapshot = self.store.toa_soan_snapshot()
        data = reader.list_stories(snapshot)
        labels = [u.get("label") for u in data["unrecognized"]]
        self.assertIn("LAM-LINH-TINH", labels)
        self.assertIn("TOASOAN %s CONG-A" % SLUG, labels)
        stats = self.app._toa_soan_story_stats(snapshot, SLUG)
        # children live: chuong + dat ten sai + viec tieu de slug
        # khac (con cua viec me nen van dem) = 3; cong them viec
        # cong sai nguoi nhan = 1 -> tong 4, rieng unrecognized
        # cong them = 1 (viec slug khac khong dem 2 lan: no da
        # nam trong children nen bi loai khoi extra).
        self.assertEqual(stats["live_tasks"], 4)
        self.assertEqual(stats["unrecognized_tasks"], 1)

    def test_stats_no_unrecognized_is_zero(self):
        self._story(ledger=False)
        snapshot = self.store.toa_soan_snapshot()
        stats = self.app._toa_soan_story_stats(snapshot, SLUG)
        self.assertEqual(stats["live_tasks"], 1)
        self.assertEqual(stats["unrecognized_tasks"], 0)

    def test_confirm_page_shows_full_count_and_note(self):
        self._story_with_unrecognized()
        cookie, csrf = self.login()
        resp = self.get("/toa-soan/%s/xoa" % SLUG, cookie)
        body = resp.body.decode("utf-8")
        self.assertEqual(resp.status, 200)
        self.assertIn("Việc con đang sống: 4", body)
        self.assertIn("Trong đó có 1 việc đặt tên sai / cổng sai "
                      "người nhận", body)


# --------------------------------------------------------------- F11
class TestF11PurgeConfirm(UiFixture, _StoryHelper):
    def _make_orphan(self):
        parent, chapter, _final = self._story(ledger=False)
        self.post("/toa-soan/%s/xoa" % SLUG, *self.login(),
                  {"reason": "truyen thu", "confirm": "yes"})
        self.store.delete_task(chapter["task_id"], "muse-chinh",
                               "assigned_from", "ly do", client_key="k1")
        self.store.delete_task(parent["task_id"], "owner", "owner",
                               "ly do", client_key="k2")
        self.store.hard_delete_task(chapter["task_id"], "owner",
                                    "owner")
        self.store.hard_delete_task(parent["task_id"], "owner",
                                    "owner")

    def test_get_confirm_page(self):
        self._make_orphan()
        cookie, csrf = self.login()
        resp = self.get("/toa-soan/%s/go-khoi-danh-sach" % SLUG, cookie)
        body = resp.body.decode("utf-8")
        self.assertEqual(resp.status, 200)
        self.assertIn("khỏi danh sách đã xóa?", body)
        self.assertIn("không hoàn tác được", body)
        self.assertIn('name="confirm"', body)

    def test_post_without_confirm_does_not_purge(self):
        self._make_orphan()
        cookie, csrf = self.login()
        resp = self.post("/toa-soan/%s/go-khoi-danh-sach" % SLUG,
                         cookie, csrf, {})
        self.assertNotEqual(resp.status, 302)
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())

    def test_post_with_confirm_purges(self):
        self._make_orphan()
        cookie, csrf = self.login()
        resp = self.post("/toa-soan/%s/go-khoi-danh-sach" % SLUG,
                         cookie, csrf, {"confirm": "yes"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(self.store.toa_soan_deleted_stories(), {})

    def test_get_confirm_parent_exists_409(self):
        self._story(ledger=False)
        cookie, csrf = self.login()
        self.post("/toa-soan/%s/xoa" % SLUG, cookie, csrf,
                  {"reason": "truyen thu", "confirm": "yes"})
        resp = self.get("/toa-soan/%s/go-khoi-danh-sach" % SLUG, cookie)
        self.assertEqual(resp.status, 409)
        self.assertIn("Việc mẹ vẫn còn", resp.body.decode("utf-8"))

    def test_list_page_links_to_confirm_not_direct_post(self):
        self._make_orphan()
        cookie, csrf = self.login()
        resp = self.get("/toa-soan", cookie)
        body = resp.body.decode("utf-8")
        self.assertIn('href="/toa-soan/%s/go-khoi-danh-sach"' % SLUG,
                      body)
        self.assertNotIn('<form method="post" action="/toa-soan/%s/'
                         "go-khoi-danh-sach" % SLUG, body)
        # Mo trang chi tiet truyen da xoa: cung la link, khong
        # phai form POST truc tiep.
        resp = self.get("/toa-soan/%s" % SLUG, cookie)
        body = resp.body.decode("utf-8")
        self.assertIn('href="/toa-soan/%s/go-khoi-danh-sach"' % SLUG,
                      body)
        self.assertNotIn('<form method="post" action="/toa-soan/%s/'
                         "go-khoi-danh-sach" % SLUG, body)


# ------------------------------------------------------- Lop 3 (F7-F11)
class TestP3EndToEnd(UiFixture, _StoryHelper):
    """Kich ban dau-cuoi (lop 3): tao truyen qua form -> them
    viec dat ten sai + cong sai nguoi nhan -> trang xac nhan dem
    du -> xoa mem -> khoi phuc -> xoa lai -> lam mo coi -> trang
    xac nhan go -> go co checkbox -> slug dung lai duoc."""

    def test_full_flow(self):
        cookie, csrf = self.login()
        resp = self.post("/toa-soan/y-tuong-moi", cookie, csrf,
                         {"title": "Người giữ đèn", "idea": "Y tuong",
                          "genre": "Ngon tinh", "chapters": "10",
                          "due": "2030-01-01", "leader": "muse-chinh",
                          "outline": "muse-1996",
                          "writer": "muse-1992-a",
                          "checker": "muse-buikhatnhu",
                          "dedupe_token": "tok-p3-e2e"})
        self.assertEqual(resp.status, 302, resp.body[:300])
        parent = next(
            t for t in self.store.list_tasks().values()
            if (t.get("title") or "").startswith("TOASOAN %s |" % SLUG))
        chapter = self._task2(
            "muse-chinh", "TOASOAN %s C001 VIET" % SLUG, "Viết",
            ["muse-phu"], parent=parent["task_id"])
        self._task2("muse-chinh", "LAM-LINH-TINH", "Viec linh tinh",
                    ["muse-phu"], parent=parent["task_id"])
        self._task2("owner", "TOASOAN %s CONG-A" % SLUG, "Duyệt",
                    ["muse-phu"])
        # Trang xac nhan dem du: 1 chuong + 1 dat ten sai + 1 cong
        # sai nguoi nhan = 3.
        resp = self.get("/toa-soan/%s/xoa" % SLUG, cookie)
        body = resp.body.decode("utf-8")
        self.assertEqual(resp.status, 200)
        self.assertIn("Việc con đang sống: 3", body)
        # Xoa mem -> khoi phuc -> xoa lai.
        resp = self.post("/toa-soan/%s/xoa" % SLUG, cookie, csrf,
                         {"reason": "truyen thu", "confirm": "yes"})
        self.assertEqual(resp.status, 302)
        resp = self.post("/toa-soan/%s/khoi-phuc" % SLUG, cookie, csrf)
        self.assertEqual(resp.status, 302)
        self.assertIsNotNone(reader.build_story_view(
            self.store.toa_soan_snapshot(), SLUG))
        resp = self.post("/toa-soan/%s/xoa" % SLUG, cookie, csrf,
                         {"reason": "truyen thu", "confirm": "yes"})
        self.assertEqual(resp.status, 302)
        # Lam mo coi: xoa han ca cay viec (tu la len goc).
        for task in list(self.store.list_tasks().values()):
            if task.get("parent_task_id") == parent["task_id"]:
                self.store.delete_task(
                    task["task_id"], "muse-chinh", "assigned_from",
                    "ly do", client_key="e2e-%s" % task["task_id"])
        self.store.delete_task(parent["task_id"], "owner", "owner",
                               "ly do", client_key="e2e-parent")
        # Xoa han tu la len goc (nguoc thu tu chen: viec me chen
        # truoc nen phai xoa sau cung, neu khong 409 has_children).
        for task in reversed(list(self.store.list_tasks().values())):
            if task.get("status") == "da-xoa":
                self.store.hard_delete_task(task["task_id"], "owner",
                                            "owner")
        # Trang xac nhan go: GET 200, POST khong checkbox khong
        # go, POST co checkbox thi go xong, slug dung lai duoc.
        resp = self.get("/toa-soan/%s/go-khoi-danh-sach" % SLUG, cookie)
        self.assertEqual(resp.status, 200)
        resp = self.post("/toa-soan/%s/go-khoi-danh-sach" % SLUG,
                         cookie, csrf, {})
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())
        resp = self.post("/toa-soan/%s/go-khoi-danh-sach" % SLUG,
                         cookie, csrf, {"confirm": "yes"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(self.store.toa_soan_deleted_stories(), {})
        task, dup = self.store.create_task(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", "viet", ["muse-chinh"], _future(2),
            "ck-p3-e2e-new", leader_account="muse-chinh")
        self.assertFalse(dup)


if __name__ == "__main__":
    unittest.main()

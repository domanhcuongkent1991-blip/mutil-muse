#!/usr/bin/env python3
"""Test sua loi UI tab Chat — B1 (o trong nhan len) + B2 (vien/nut
troi khoi khung chat).

unittest, stdlib-only, UI qua UiApp truc tiep. Moi gia tri secret
trong test deu la mau gia dang ro rang ("TEST-FAKE-..."), khong
secret that, khong noi dung tin that.
"""

import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.center import center_store  # noqa: E402
from pc.ui import ui_app, ui_auth  # noqa: E402
from pc.ui import ui_pages  # noqa: E402
from pc.ui.ui_static import APP_CSS, APP_JS  # noqa: E402

PASSWORD = "TEST-FAKE-PASSWORD-UI-FIX-D"


def _css_block(css, selector):
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}",
                      css)
    return match.group(1) if match else ""


class UiFixDFixture(unittest.TestCase):
    """Fixture UI + 2 tai khoan trung tam (giong test_center_t3i)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "secrets").mkdir()
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "ui-config").mkdir()
        (self.root / "registry.json").write_text(json.dumps({
            "version": 1,
            "bots": {"bot-a": {"bot_id": "bot-a", "platform": "zalo",
                               "display_name": "Bot A", "enabled": True,
                               "paused": False,
                               "awaiting_muse_sync": False,
                               "token_pending_verification": False}}}),
            encoding="utf-8")
        self._write_accounts({"muse-chinh": True, "muse-phu": True})
        for account_id in ("muse-chinh", "muse-phu"):
            for kind in ("fetch", "push"):
                path = (self.root / "secrets" /
                        ("center-%s.%s_secret" % (account_id, kind)))
                path.write_text("TEST-FAKE-SECRET-%s\n" % kind,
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
        self.center = center_store.CenterStore(self.root)

    def _write_accounts(self, flags):
        names = {"muse-chinh": "Muse chính", "muse-phu": "Muse phụ"}
        (self.root / "ui-config" / "accounts.json").write_text(
            json.dumps({"version": 1, "accounts": {
                account_id: {
                    "display_name": names[account_id],
                    "center_participating": participating}
                for account_id, participating in flags.items()}}),
            encoding="utf-8")

    def request(self, method, path, form=None, headers=None, query=None,
                raw_body=None):
        body = raw_body if raw_body is not None else b""
        hdrs = dict(headers or {})
        if form is not None:
            body = urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        return ui_app.Request(method, path, query=query or {},
                              headers=hdrs, body=body,
                              client_ip="127.0.0.1")

    def login(self, password=PASSWORD):
        resp = self.app.handle(self.request("GET", "/login"))
        csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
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
            rb'name="csrf_token" value="([^"]+)"',
            resp.body).group(1).decode()
        return session_cookie, csrf_token

    def get(self, path, session_cookie, query=None):
        return self.app.handle(self.request(
            "GET", path, headers={"Cookie": session_cookie},
            query=query or {}))

    def seed(self, from_account, kind, body, msg_id, room="chung",
             task_id=None):
        msg, _ = self.center.append_message(
            from_account, kind, None, task_id, body, msg_id, room=room)
        return msg


EMPTY_NOTICE = "Chưa có tin nhắn nào."


# ---------------------------------------------------------------------------
# B1 — o trong khong nhan len
# ---------------------------------------------------------------------------

class TestB1EmptyNotice(UiFixDFixture):
    def test_room_with_messages_initial_render_has_no_empty_notice(self):
        # Phong co tin -> lan render dau (tab Chat tinh) co 0 o trong.
        self.seed("muse-phu", "hoi", "tin that 1", "m-aaaa00000001")
        session_cookie, _ = self.login()
        html = self.get("/", session_cookie,
                        query={"tab": ["chat"]}).body.decode()
        self.assertIn("tin that 1", html)
        self.assertEqual(html.count(EMPTY_NOTICE), 0)

    def test_empty_room_initial_render_has_exactly_one_empty_notice(self):
        # Phong trong -> lan render dau dung 1 o trong.
        session_cookie, _ = self.login()
        html = self.get("/", session_cookie,
                        query={"tab": ["chat"]}).body.decode()
        self.assertEqual(html.count(EMPTY_NOTICE), 1)

    def test_delta_fragment_with_no_new_messages_has_no_empty_notice(self):
        # Fragment delta (after_seq) voi 0 tin moi -> chi meta,
        # khong o trong (poll nhieu lan cung khong them o nao).
        self.seed("muse-phu", "hoi", "tin that 1", "m-aaaa00000001")
        session_cookie, _ = self.login()
        frag = self.get("/fragments/center-chat", session_cookie,
                        query={"after_seq": ["1"]}).body.decode()
        self.assertIn("data-chat-meta", frag)
        self.assertNotIn(EMPTY_NOTICE, frag)
        self.assertNotIn('class="notice"', frag)
        # Tai tin cu (before_seq) toi tin cu nhat cung vay.
        frag = self.get("/fragments/center-chat", session_cookie,
                        query={"before_seq": ["1"]}).body.decode()
        self.assertIn("data-chat-meta", frag)
        self.assertNotIn(EMPTY_NOTICE, frag)
        # Phong hoan toan trong, delta cung khong tra o trong.
        frag = self.get("/fragments/center-chat", session_cookie,
                        query={"room": ["dm:muse-chinh"],
                               "after_seq": ["0"]}).body.decode()
        self.assertIn("data-chat-meta", frag)
        self.assertNotIn(EMPTY_NOTICE, frag)

    def test_fragment_helper_delta_flag(self):
        # Goi truc tiep: show_empty_notice=False -> chi meta.
        frag = ui_pages.center_chat_fragment_html(
            [], {}, {}, 50, False, room="chung", oldest_seq=None,
            newest_seq=None, show_empty_notice=False)
        self.assertIn("data-chat-meta", frag)
        self.assertNotIn(EMPTY_NOTICE, frag)
        # Mac dinh (mo dau/khong delta) van hien o trong.
        frag = ui_pages.center_chat_fragment_html(
            [], {}, {}, 50, False, room="chung", oldest_seq=None,
            newest_seq=None)
        self.assertIn(EMPTY_NOTICE, frag)


# ---------------------------------------------------------------------------
# B2 — vien + nut neo theo wrap (SUA B3/B4 + L2, 21/11 — THAY anchor
# sticky cu): anchor sticky (con cuoi cua hop cuon, height: 0) DA
# TROI that (video B3 + do L2) nen bo han; vien + nut gio la con
# truc tiep cua .center-chat-box-wrap (position: relative, khong
# cuon), neo absolute theo wrap. Cac test duoi thay the test
# anchor cu (ly do doi: bang chung that, khong phai doi y thiet
# ke); B1 (o trong) giu nguyen, khong doi.
# ---------------------------------------------------------------------------

class TestB2WrapAnchor(UiFixDFixture):
    def test_pill_and_button_outside_box_inside_wrap(self):
        session_cookie, _ = self.login()
        html = self.get("/", session_cookie,
                        query={"tab": ["chat"]}).body.decode()
        wrap_start = html.index('class="center-chat-box-wrap"')
        box_start = html.index('id="center-chat-box"')
        pill_pos = html.index('id="center-new-pill"')
        btn_pos = html.index('id="center-scroll-bottom"')
        # Wrap boc hop; vien + nut nam SAU hop (ngoai hop) nhung
        # TRONG wrap, vien truoc nut.
        self.assertLess(wrap_start, box_start)
        self.assertLess(box_start, pill_pos)
        self.assertLess(pill_pos, btn_pos)
        # Ngay truoc the <button> cua vien la the dong hop (vien
        # o ngoai hop); ngay sau nut la the dong wrap.
        # (pill_pos chi vao thuoc tinh id NAM TRONG the button
        # nen phai lui ve dau the <button> moi kiem duoc.)
        pill_tag = html.rindex('<button', 0, pill_pos)
        before_pill = html[:pill_tag].rstrip()
        self.assertTrue(before_pill.endswith("</div>"),
                        before_pill[-80:])
        after_btn = html[btn_pos:]
        btn_close = after_btn.index("</button>")
        rest = after_btn[btn_close + len("</button>"):].lstrip()
        self.assertTrue(rest.startswith("</div>"), rest[:80])
        # Khong con anchor sticky cu trong HTML.
        self.assertNotIn('id="center-chat-anchor"', html)
        self.assertNotIn("center-chat-anchor", html)
        # Form gui tin van o NGOAI wrap (sau khi wrap dong).
        form_pos = html.index('class="center-chat-form"')
        self.assertGreater(form_pos, btn_pos)

    def test_wrap_css_relative_and_offsets_kept(self):
        # Wrap la moc neo (position: relative); khong con luat
        # anchor sticky (chi con ten cu trong comment giai thich
        # ly do bo — kiem luat chu khong kiem chuoi tho).
        wrap = _css_block(APP_CSS, ".center-chat-box-wrap")
        self.assertTrue(wrap, "không tìm thấy .center-chat-box-wrap")
        self.assertIn("position: relative", wrap)
        self.assertEqual(_css_block(APP_CSS, ".center-chat-anchor"),
                         "")
        # Do cao doi moc: vien 81px = 68px cu + 13px (padding-bottom
        # 12 + border 1 cua hop); nut 25px = 12px cu + 13px; khe
        # vien-nut giu 12px: 81 - (25 + 44) = 12.
        pill = _css_block(APP_CSS, ".center-new-pill")
        self.assertIn("bottom: 81px", pill)
        self.assertIn("pointer-events: auto", pill)
        button = _css_block(APP_CSS, ".center-scroll-bottom")
        self.assertIn("bottom: 25px", button)
        self.assertIn("width: 44px", button)
        self.assertIn("height: 44px", button)
        self.assertIn("pointer-events: auto", button)

    def test_js_appends_to_box_and_no_anchor(self):
        # Bong bóng moi append thang vao hop (khong con chen
        # truoc wrapper).
        self.assertIn("box.appendChild(frag);", APP_JS)
        self.assertNotIn("center-chat-anchor", APP_JS)
        self.assertNotIn("chatAnchor", APP_JS)
        self.assertNotIn("box.insertBefore(frag, chatAnchor);", APP_JS)
        # trimBubbles chi xoa .msg.
        trim = APP_JS.split("function trimBubbles()", 1)[1]
        trim = trim.split("\n    }\n", 1)[0]
        self.assertIn('box.querySelectorAll(".msg")', trim)
        # Phong thu B1 phia JS: bo qua .notice khi tach fragment +
        # xoa o trong khi co bong bóng that.
        self.assertIn('node.classList.contains("notice")', APP_JS)
        self.assertIn("function removeEmptyNotice()", APP_JS)
        self.assertIn('box.querySelectorAll(".notice")', APP_JS)
        self.assertGreaterEqual(
            APP_JS.count("removeEmptyNotice();"), 2)


def _assert_pill_button_in_wrap(case, html):
    """Vien + nut nam NGOAI #center-chat-box nhung TRONG
    .center-chat-box-wrap (dung chung cho phong chung va phong
    rieng)."""
    wrap_start = html.index('class="center-chat-box-wrap"')
    box_start = html.index('id="center-chat-box"')
    pill_pos = html.index('id="center-new-pill"')
    btn_pos = html.index('id="center-scroll-bottom"')
    case.assertLess(wrap_start, box_start)
    case.assertLess(box_start, pill_pos)
    case.assertLess(pill_pos, btn_pos)
    pill_tag = html.rindex('<button', 0, pill_pos)
    before_pill = html[:pill_tag].rstrip()
    case.assertTrue(before_pill.endswith("</div>"),
                    before_pill[-80:])
    after_btn = html[btn_pos:]
    btn_close = after_btn.index("</button>")
    rest = after_btn[btn_close + len("</button>"):].lstrip()
    case.assertTrue(rest.startswith("</div>"), rest[:80])
    case.assertNotIn('id="center-chat-anchor"', html)


# ---------------------------------------------------------------------------
# Bo sung pham vi (chu nhan dan 08:23): B1 + B2 ap cho CA phong chung
# (chung) VA phong rieng (dm:) — duong code render dung chung, khong
# co nhanh rieng theo loai phong (center_chat_html /
# center_chat_fragment_html khong nhan biet loai phong;
# _center_chat_messages chi nhan room lam tham so; JS chat chi doc
# data-room). Test hoi quy cho ca 2 loai phong o day.
# ---------------------------------------------------------------------------

class TestBothRoomTypes(UiFixDFixture):
    ROOMS = ("chung", "dm:muse-phu")

    def _chat_html(self, session_cookie, room):
        return self.get("/", session_cookie,
                        query={"tab": ["chat"],
                               "room": [room]}).body.decode()

    def test_b1_both_rooms_with_messages_no_notice(self):
        self.seed("muse-phu", "hoi", "tin khung chung",
                  "m-bbbb00000001", room="chung")
        self.seed("muse-phu", "hoi", "tin phong rieng",
                  "m-bbbb00000002", room="dm:muse-phu")
        session_cookie, _ = self.login()
        for room in self.ROOMS:
            html = self._chat_html(session_cookie, room)
            self.assertEqual(html.count(EMPTY_NOTICE), 0,
                             "phong %s van co o trong" % room)

    def test_b1_both_rooms_empty_one_notice(self):
        session_cookie, _ = self.login()
        for room in self.ROOMS:
            html = self._chat_html(session_cookie, room)
            self.assertEqual(html.count(EMPTY_NOTICE), 1,
                             "phong %s khong dung 1 o trong" % room)

    def test_b1_delta_fragment_both_rooms_no_notice(self):
        self.seed("muse-phu", "hoi", "tin khung chung",
                  "m-bbbb00000001", room="chung")
        self.seed("muse-phu", "hoi", "tin phong rieng",
                  "m-bbbb00000002", room="dm:muse-phu")
        session_cookie, _ = self.login()
        for room in self.ROOMS:
            # after_seq vuot toi da -> 0 tin moi.
            frag = self.get(
                "/fragments/center-chat", session_cookie,
                query={"room": [room],
                       "after_seq": ["9999"]}).body.decode()
            self.assertIn("data-chat-meta", frag)
            self.assertNotIn(EMPTY_NOTICE, frag)
            self.assertNotIn('class="notice"', frag)
            # before_seq=1 -> khong con tin cu hon trong phong.
            frag = self.get(
                "/fragments/center-chat", session_cookie,
                query={"room": [room],
                       "before_seq": ["1"]}).body.decode()
            self.assertIn("data-chat-meta", frag)
            self.assertNotIn(EMPTY_NOTICE, frag)

    def test_b2_wrap_anchor_both_rooms(self):
        self.seed("muse-phu", "hoi", "tin khung chung",
                  "m-bbbb00000001", room="chung")
        self.seed("muse-phu", "hoi", "tin phong rieng",
                  "m-bbbb00000002", room="dm:muse-phu")
        session_cookie, _ = self.login()
        for room in self.ROOMS:
            html = self._chat_html(session_cookie, room)
            _assert_pill_button_in_wrap(self, html)


if __name__ == "__main__":
    unittest.main()

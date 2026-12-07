#!/usr/bin/env python3
"""Test khoa chong trung report-done theo vong (07/12/2026).

Su co goc (seq 5156, muse-buikhatnhu, viec t-ddaf21361213): lenh
--report-done vong 2 bi nuot lang — khoa co dinh
``report-done:<tai khoan>:<ma viec>`` da dung o vong 1 nen
enqueue_status/enqueue_message tra ve dong cu, khong ghi dong
moi; lenh van thoat 0. Nguoi kiem phai ghi tay 2 dong tuong
duong qua --status + --message-kind voi khoa tay ":vong2".

Ban sua (center_outbox._report_done_dedupe_key): moi vong bao
la mot khoa rieng ``report-done:<acc>:<task>:v<N>``; khoa cu
khong hau to tinh la vong 1. Vong 2 co cung noi dung phieu voi
vong 1 van phai qua (seq 5151 ghi "noi dung phieu khong doi")
nen chi bam noi dung bao cao la KHONG du — phai danh so vong.
Goi lai cung vong khi dong vong do chua day len hub thi tai
dung khoa vong do (thu lai, khong phai vong moi) de giu tinh
idempotent goi-lai-cung-vong (28/11).

Lop 1 (don vi, khong hub): TestReportDoneVong.
Lop 2 (gia lap may that — hub T1 that trong tien trinh):
TestReportDoneVongHub (ke thua CenterMuseFixture).
Lop 3 (gia lap luong nguoi dung — dung luong su co that):
TestReportDoneVongLuongThat (vong 1 -> day -> tra lai ->
vong 2 cung noi dung phieu -> day -> hub co du 2 bao cao).

unittest, stdlib-only, HTTP that tren localhost, khong secret
that. Muc tin trong test deu la du lieu gia.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# Import fixture TRUOC: module nay chen muse-side + repo root vao
# sys.path (can cho center_outbox ben duoi).
from tests.unit.test_center_muse_side import CenterMuseFixture  # noqa: E402

import center_outbox  # noqa: E402
from pc.center import center_store as store_mod  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
OUTBOX_CLI = REPO_ROOT / "muse-side" / "center_outbox.py"

ACC = "muse-buikhatnhu"
ACC_HUB = "muse-phu"
TASK = "t-ddaf21361213"
BODY_V1 = "Phieu DAT vong 1: C001-C003 dat, 0 P0, 0 P1, 1 P2."
BODY_V2 = "Phieu DAT vong 2: da sua theo phieu vong 1, kiem lai dat."


def _advance_cursor_to_end(root, account_id):
    """Mo phong day het outbox: tien con tro qua dong cuoi."""
    _rows, total, _ = center_outbox.read_outbox(root)
    center_outbox.save_cursor(
        center_outbox._cursor_path(root, account_id), total)
    return total


def _read_rows(root):
    rows, total, _ = center_outbox.read_outbox(root)
    return rows, total


def _keys(rows):
    return [r.get("dedupe_key") for _n, r in rows]


class TestReportDoneVong(unittest.TestCase):
    """Lop 1 — don vi, khong can hub."""

    def test_vong2_sau_flush_noi_dung_khac_ghi_dong_moi(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s1, m1 = center_outbox.report_done(root, ACC, TASK, BODY_V1)
            self.assertEqual(s1["dedupe_key"],
                             "report-done:%s:%s:v1" % (ACC, TASK))
            _advance_cursor_to_end(root, ACC)
            s2, m2 = center_outbox.report_done(root, ACC, TASK, BODY_V2)
            self.assertEqual(s2["dedupe_key"],
                             "report-done:%s:%s:v2" % (ACC, TASK))
            self.assertNotEqual(m1["msg_id"], m2["msg_id"])
            self.assertNotEqual(s1["client_key"], s2["client_key"])
            rows, total = _read_rows(root)
            self.assertEqual(total, 4)
            # Moi vong: trang thai truoc, tin bao-cao ngay sau.
            self.assertEqual(
                [(r["kind"], r.get("to_status")) for _n, r in rows],
                [("status", "da-bao-xong"), ("bao-cao", None),
                 ("status", "da-bao-xong"), ("bao-cao", None)])
            self.assertEqual(rows[1][1]["body"], BODY_V1)
            self.assertEqual(rows[3][1]["body"], BODY_V2)

    def test_vong2_noi_dung_giong_het_van_qua(self):
        # Truong hop that seq 5151 ("noi dung phieu khong doi"):
        # chi bam noi dung se van chan vong 2 — phai danh so vong.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _s1, m1 = center_outbox.report_done(root, ACC, TASK, BODY_V1)
            _advance_cursor_to_end(root, ACC)
            _s2, m2 = center_outbox.report_done(root, ACC, TASK, BODY_V1)
            _r, total = _read_rows(root)
            self.assertEqual(total, 4)
            self.assertNotEqual(m1["msg_id"], m2["msg_id"])

    def test_goi_lai_cung_vong_chua_flush_khong_sinh_trung(self):
        # Tinh idempotent 28/11 van giu: goi lien nhau (chua day)
        # tra ve cung msg_id, khong ghi dong moi.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _s1, m1 = center_outbox.report_done(root, ACC, TASK, BODY_V1)
            _s2, m2 = center_outbox.report_done(root, ACC, TASK, BODY_V1)
            self.assertEqual(m1["msg_id"], m2["msg_id"])
            _r, total = _read_rows(root)
            self.assertEqual(total, 2)
            _advance_cursor_to_end(root, ACC)
            _s3, m3 = center_outbox.report_done(root, ACC, TASK, BODY_V2)
            _s4, m4 = center_outbox.report_done(root, ACC, TASK, BODY_V2)
            self.assertEqual(m3["msg_id"], m4["msg_id"])
            _r, total = _read_rows(root)
            self.assertEqual(total, 4)

    def test_ba_vong_lien_tiep(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for body in (BODY_V1, BODY_V2, BODY_V1):
                center_outbox.report_done(root, ACC, TASK, body)
                _advance_cursor_to_end(root, ACC)
            rows, total = _read_rows(root)
            self.assertEqual(total, 6)
            self.assertEqual(
                _keys(rows),
                ["report-done:%s:%s:v%d" % (ACC, TASK, n)
                 for n in (1, 1, 2, 2, 3, 3)])

    def test_khoa_cu_khong_hau_to_tinh_la_vong1(self):
        # Outbox doi that da co dong vong 1 voi khoa cu (truoc ban
        # sua): vong ke tiep phai la :v2, khong phai :v1.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy = "report-done:%s:%s" % (ACC, TASK)
            center_outbox.enqueue_status(
                root, ACC, TASK, "da-bao-xong", dedupe_key=legacy)
            legacy_m = center_outbox.enqueue_message(
                root, ACC, "bao-cao", BODY_V1, task_id=TASK,
                dedupe_key=legacy)
            _advance_cursor_to_end(root, ACC)
            s2, m2 = center_outbox.report_done(root, ACC, TASK, BODY_V1)
            self.assertEqual(s2["dedupe_key"],
                             "report-done:%s:%s:v2" % (ACC, TASK))
            _r, total = _read_rows(root)
            self.assertEqual(total, 4)
            self.assertNotEqual(m2["msg_id"], legacy_m["msg_id"])

    def test_vong_dang_do_hoan_thanh_cap_khi_goi_lai(self):
        # Crash giua 2 dong: chi co dong trang thai :v1 (chua day).
        # Goi lai phai hoan thanh cap (them tin), khong mo vong moi.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            center_outbox.enqueue_status(
                root, ACC, TASK, "da-bao-xong",
                dedupe_key="report-done:%s:%s:v1" % (ACC, TASK))
            s2, m2 = center_outbox.report_done(root, ACC, TASK, BODY_V1)
            self.assertEqual(s2["dedupe_key"],
                             "report-done:%s:%s:v1" % (ACC, TASK))
            rows, total = _read_rows(root)
            self.assertEqual(total, 2)
            self.assertEqual(rows[1][1]["kind"], "bao-cao")
            self.assertEqual(m2["dedupe_key"],
                             "report-done:%s:%s:v1" % (ACC, TASK))

    def test_khoa_tay_vong2_khong_lam_lech_dem_vong(self):
        # Tinh huong that o outbox doi that: dong vong 1 khoa cu +
        # 2 dong workaround tay ":vong2" (seq 5156). Khoa tay khong
        # dung dang :vN nen khong tinh vao dem vong, nhung cung
        # khong va cham: vong moi van la :v2 (khoa khac ":vong2").
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy = "report-done:%s:%s" % (ACC, TASK)
            center_outbox.enqueue_status(
                root, ACC, TASK, "da-bao-xong", dedupe_key=legacy)
            center_outbox.enqueue_message(
                root, ACC, "bao-cao", BODY_V1, task_id=TASK,
                dedupe_key=legacy)
            manual = "report-done:%s:%s:vong2" % (ACC, TASK)
            center_outbox.enqueue_status(
                root, ACC, TASK, "da-bao-xong", dedupe_key=manual)
            center_outbox.enqueue_message(
                root, ACC, "bao-cao", BODY_V1, task_id=TASK,
                dedupe_key=manual)
            _advance_cursor_to_end(root, ACC)
            s2, _m2 = center_outbox.report_done(root, ACC, TASK, BODY_V1)
            self.assertEqual(s2["dedupe_key"],
                             "report-done:%s:%s:v2" % (ACC, TASK))
            _r, total = _read_rows(root)
            self.assertEqual(total, 6)

    def test_cli_hai_vong(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body1 = root / "bao-cao-v1.txt"
            body1.write_text(BODY_V1, encoding="utf-8")
            body2 = root / "bao-cao-v2.txt"
            body2.write_text(BODY_V1, encoding="utf-8")  # cung noi dung
            for body_file in (body1, body2):
                proc = subprocess.run(
                    [sys.executable, str(OUTBOX_CLI), "--root", str(root),
                     "--account-id", ACC, "--task-id", TASK,
                     "--report-done", "--body-file", str(body_file)],
                    capture_output=True, text=True, timeout=30)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                _advance_cursor_to_end(root, ACC)
            _r, total = _read_rows(root)
            self.assertEqual(total, 4)


class TestReportDoneVongHub(CenterMuseFixture):
    """Lop 2 — gia lap may that: hub T1 that trong tien trinh,
    day that qua flush."""

    def _flush_all(self):
        for _ in range(12):
            result = center_outbox.flush(
                self.muse_root, ACC_HUB,
                log_fn=self.logs.append, alert_fn=self._alert)
            if not result.get("pending"):
                break

    def _dua_viec_ve_dang_lam(self, task_id):
        # Luong that cua worker: nhan viec -> dang lam -> moi
        # duoc bao xong (moi -> da-bao-xong thang bi hub tra 400
        # bad_transition).
        center_outbox.enqueue_status(
            self.muse_root, ACC_HUB, task_id, "da-nhan")
        center_outbox.enqueue_status(
            self.muse_root, ACC_HUB, task_id, "dang-lam")
        self._flush_all()

    def test_vong2_len_hub_du_2_bao_cao(self):
        _status, body = self.create_task()
        task_id = body["task_id"]
        self._dua_viec_ve_dang_lam(task_id)
        s1, m1 = center_outbox.report_done(
            self.muse_root, ACC_HUB, task_id, BODY_V1)
        self._flush_all()
        s2, m2 = center_outbox.report_done(
            self.muse_root, ACC_HUB, task_id, BODY_V1)  # cung noi dung
        self._flush_all()
        self.assertNotEqual(m1["msg_id"], m2["msg_id"])
        _s, feed = self.gw_get("/v1/center/%s/feed?since=0" % ACC_HUB)
        bao_cao = [e for e in feed["events"]
                   if e["kind"] == "message"
                   and isinstance(e.get("record"), dict)
                   and e["record"].get("kind") == "bao-cao"]
        self.assertEqual(len(bao_cao), 2)
        self.assertEqual(
            [e["record"]["body"] for e in bao_cao], [BODY_V1, BODY_V1])
        store = store_mod.CenterStore(self.pc_root)
        self.assertEqual(store.get_task(task_id)["status"], "da-bao-xong")


class TestReportDoneVongLuongThat(CenterMuseFixture):
    """Lop 3 — gia lap luong nguoi dung: dung trinh tu su co that
    seq 5156 (vong 1 -> day -> chu nhiem tra lai -> sua -> vong 2
    cung noi dung phieu -> day -> hub co du 2 bao cao, viec dong
    lai da-bao-xong)."""

    def _flush_all(self):
        for _ in range(12):
            result = center_outbox.flush(
                self.muse_root, ACC_HUB,
                log_fn=self.logs.append, alert_fn=self._alert)
            if not result.get("pending"):
                break

    def _dua_viec_ve_dang_lam(self, task_id):
        center_outbox.enqueue_status(
            self.muse_root, ACC_HUB, task_id, "da-nhan")
        center_outbox.enqueue_status(
            self.muse_root, ACC_HUB, task_id, "dang-lam")
        self._flush_all()

    def test_luong_vong2_sau_tra_lai(self):
        _status, body = self.create_task()
        task_id = body["task_id"]
        self._dua_viec_ve_dang_lam(task_id)
        # Vong 1: bao xong, day len hub.
        _s1, m1 = center_outbox.report_done(
            self.muse_root, ACC_HUB, task_id, BODY_V1)
        self._flush_all()
        store = store_mod.CenterStore(self.pc_root)
        self.assertEqual(store.get_task(task_id)["status"], "da-bao-xong")
        # Chu nhiem tra lai de sua (da-bao-xong -> dang-lam).
        _task, duplicate = store.change_status(
            task_id, "dang-lam", "owner", "assigned_from",
            "Tra lai: sua 1 diem P2", "return-1")
        self.assertFalse(duplicate)
        self.assertEqual(store.get_task(task_id)["status"], "dang-lam")
        # Vong 2: bao lai, CUNG noi dung phieu (nhu seq 5151).
        _s2, m2 = center_outbox.report_done(
            self.muse_root, ACC_HUB, task_id, BODY_V1)
        self.assertNotEqual(m1["msg_id"], m2["msg_id"])
        self._flush_all()
        # Hub: viec dong lai da-bao-xong, du 2 tin bao-cao.
        self.assertEqual(store.get_task(task_id)["status"], "da-bao-xong")
        _s, feed = self.gw_get("/v1/center/%s/feed?since=0" % ACC_HUB)
        bao_cao = [e for e in feed["events"]
                   if e["kind"] == "message"
                   and isinstance(e.get("record"), dict)
                   and e["record"].get("kind") == "bao-cao"
                   and e["record"].get("task_id") == task_id]
        self.assertEqual(len(bao_cao), 2)
        # Vong 2 khong bi tinh la bao tien do bo sung (V3-GC-01):
        # ca 2 tin deu la bao cao hoan thanh vong rieng.
        self.assertEqual(
            [e["record"].get("report_role") for e in bao_cao],
            ["completion", "completion"])


if __name__ == "__main__":
    unittest.main()

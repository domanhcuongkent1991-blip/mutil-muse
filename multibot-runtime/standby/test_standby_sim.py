#!/usr/bin/env python3
"""Test mo phong trung tam phu (cold standby) — chay tren ban sao.

KHONG cham hub that dang chay, KHONG cham PC that. Moi du lieu la
gia lap trong thu muc tam; HOME duoc doi sang thu muc tam TRUOC
khi nap module standby de moi duong dan (mirror/state/leader) deu
nam trong tam, khong dung den ~/workspace that.

Kich ban day du (theo nhiem vu):
  PC bat -> phu dong bo -> PC tat -> phu len LEADER -> ghi vai
  event tren phu -> PC bat lai -> dong bo ve -> phu ha cap ->
  doi chieu dem + hash + rebuild khop 100%.

Chay: python3 -m unittest test_standby_sim -v
Chi dung thu vien chuan Python (unittest).
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

TMP_HOME = tempfile.mkdtemp(prefix="standby-sim-home-")
os.environ["HOME"] = TMP_HOME
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, "/home/hatch/workspace/multibot-code/pc/center")
sys.path.insert(0, "/home/hatch/workspace/multibot-code/shared")
# De `from pc.center import toa_soan_reader` (lazy import trong
# center_store: _check_title_slug / _toa_soan_final_blocked_locked)
# tim duoc goi pc khi test chay update_task/delete_task (1.4.0).
sys.path.insert(0, "/home/hatch/workspace/multibot-code")

import center_store  # noqa: E402

from standby_common import (  # noqa: E402
    HUB_ID_PC,
    boot_id,
    HUB_ID_STANDBY,
    LEADER_ROOT,
    MODE_PATH,
    PROBE_STATE_PATH,
    atomic_write_json,
    append_jsonl,
    now_iso,
    read_json,
    snapshot_hash,
    write_mode_state,
)
from standby_failback import (  # noqa: E402
    HttpReceiverTarget,
    LocalPCReader,
    LocalStoreTarget,
    compute_delta,
    do_failback,
    plan_replay,
)
from standby_failover import do_failover  # noqa: E402
from standby_store import GapError, StandbyMirror  # noqa: E402


def make_fake_pc(root):
    """Store that gia lap PC, co san 3 viec + tin + 1 file."""
    root = Path(root)
    (root / "ui-config").mkdir(parents=True, exist_ok=True)
    atomic_write_json(root / "ui-config" / "accounts.json", {
        "accounts": {
            "muse-chinh": {"display_name": "muse-chinh",
                           "center_participating": True},
            "muse-1996": {"display_name": "muse-1996",
                          "center_participating": True},
            "muse-1992-a": {"display_name": "muse-1992-a",
                            "center_participating": True},
            "muse-buikhatnhu": {"display_name": "muse-buikhatnhu",
                                "center_participating": True},
        }})
    store = center_store.CenterStore(root)
    t1, dup = store.create_task("owner", "Viet chuong 1", "Noi dung C1",
                                "viet", ["muse-chinh"], "2027-06-01T00:00:00+07:00", "ck-sim-t1")
    assert not dup
    t2, _ = store.create_task("owner", "Kiem chuong 2", "Noi dung C2",
                             "viet", ["muse-1996"], "2027-06-01T00:00:00+07:00", "ck-sim-t2")
    t3, _ = store.create_task("muse-chinh", "Nghien cuu A", "Noi dung A",
                             "nghien-cuu", ["muse-1992-a"], "2027-06-01T00:00:00+07:00", "ck-sim-t3")
    store.change_status(t1["task_id"], "da-nhan", "muse-chinh",
                        "assigned_to", "", "ck-sim-s1")
    store.change_status(t1["task_id"], "dang-lam", "muse-chinh",
                        "assigned_to", "", "ck-sim-s2")
    store.append_message("muse-chinh", "hoi", None, t1["task_id"],
                         "Tien do C1 the nao?", "m-a1b2c3d4e501",
                         room="chung", client_key="ck-sim-m1")
    store.change_status(t1["task_id"], "da-bao-xong", "muse-chinh",
                        "assigned_to", "Xong C1", "ck-sim-s3")
    store.append_message("muse-1996", "bao-cao", None, t2["task_id"],
                         "Bao cao C2", "m-a1b2c3d4e502",
                         room="chung", client_key="ck-sim-m2")
    meta = store.save_file("muse-chinh", "ghi-chu.txt",
                           "noi dung file demo".encode("utf-8"))
    store.append_message("muse-chinh", "hoi", None, None,
                         "Gui file dinh kem", "m-a1b2c3d4e503",
                         file_id=meta["file_id"], room="chung",
                         client_key="ck-sim-m3")
    return store, {"t1": t1, "t2": t2, "t3": t3, "file": meta}


def sync_from_store(mirror, store, limit=2):
    """Keo feed tu store that vao mirror theo trang (gia lap gateway)."""
    since = 0
    total_applied = 0
    while True:
        items, latest, floor = store.get_feed(since, limit)
        if not items:
            break
        result = mirror.apply_feed_page(items, latest, floor,
                                        origin_hub=HUB_ID_PC)
        total_applied += result["applied"]
        # Tai file tham chieu trong trang.
        for item in items:
            record = item.get("record") or {}
            file_meta = record.get("file")
            if isinstance(file_meta, dict) and file_meta.get("file_id"):
                fid = file_meta["file_id"]
                if mirror.get_file_meta(fid) is None:
                    path = store.file_bytes_path(fid)
                    mirror.write_file(fid, file_meta, Path(path).read_bytes())
        if not items or since >= latest:
            break
        since = max(e["seq"] for e in items)
        if since >= latest:
            break
    return total_applied


def feed_items_normalized(store):
    """Feed-shaped items tu store that, chuan hoa de bam."""
    items, _latest, _floor = store.get_feed(0, 100000)
    norm = []
    for item in items:
        row = dict(item)
        row["origin_hub"] = HUB_ID_PC
        row["origin_seq"] = item["seq"]
        norm.append(row)
    return norm


def file_list_from_store(store):
    out = []
    center_dir = Path(store.root) / "data" / "center" / "files"
    for meta_path in sorted(center_dir.glob("f-*.meta.json")):
        meta = read_json(meta_path, {}) or {}
        if meta.get("file_id"):
            out.append((meta["file_id"], meta.get("sha256"),
                        meta.get("file_size", 0)))
    return out


class StandbySimTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="standby-sim-"))
        self.pc_root = self.tmp / "pc"
        self.pc_store, self.seed = make_fake_pc(self.pc_root)
        # Cau hinh gia cho module standby (HOME tam).
        cfg_dir = Path(TMP_HOME) / "workspace" / "multibot-runtime" / "center-config"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(cfg_dir / "muse-chinh.json", {
            "account_id": "muse-chinh",
            "endpoint": "http://127.0.0.1:9",
            "receiver_endpoint": "http://127.0.0.1:9",
            "fetch_secret": "fake-fetch-secret-test-only",
            "push_secret": "fake-push-secret-test-only",
            "via_proxy": False,
        })
        for name in ("events.jsonl", "tasks_state.json", "seen_derived.json"):
            try:
                (Path(TMP_HOME) / "workspace" / "multibot-runtime"
                 / "standby" / "mirror" / name).unlink()
            except FileNotFoundError:
                pass
        for path in (Path(TMP_HOME) / "workspace" / "multibot-runtime"
                     / "standby" / "mirror" / "files").glob("f-*"):
            path.unlink()
        write_mode_state("STANDBY", 0, "test", "reset")
        try:
            PROBE_STATE_PATH.unlink()
        except FileNotFoundError:
            pass
        self.mirror = StandbyMirror()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_sync_mirror_khop_pc(self):
        """Dong bo PC->phu: dem + hash khop 100%."""
        applied = sync_from_store(self.mirror, self.pc_store)
        self.assertGreater(applied, 0)
        pc_counts = {
            "events": len(feed_items_normalized(self.pc_store)),
            "tasks": len(self.pc_store.list_tasks()),
        }
        counts = self.mirror.counts()
        self.assertEqual(counts["events"], pc_counts["events"])
        self.assertEqual(counts["tasks"], pc_counts["tasks"])
        self.assertEqual(counts["latest_seq"], self.pc_store.latest_seq())
        pc_hash = snapshot_hash(feed_items_normalized(self.pc_store),
                                file_list_from_store(self.pc_store))
        mirror_hash, _ = self.mirror.compute_snapshot_hash()
        self.assertEqual(mirror_hash, pc_hash)

    def test_02_lo_feed_la_binh_thuong_ghi_vet(self):
        """Lo seq do phong khong nhin thay: ghi vet, van ap duoc."""
        sync_from_store(self.mirror, self.pc_store)
        before = self.mirror.counts()["events"]
        latest = self.mirror.max_seq()
        hole_item = {"seq": latest + 5, "at": now_iso(), "kind": "message",
                     "msg_id": "m-a1b2c3d4e599",
                     "record": {"kind": "hoi", "body": "sau lo",
                                "room": "chung",
                                "from_account": "muse-chinh"}}
        result = self.mirror.apply_feed_page([hole_item], latest + 5, 1)
        self.assertEqual(result["applied"], 1)
        self.assertEqual(result["hole_events"], 4)
        self.assertEqual(self.mirror.counts()["events"], before + 1)
        # Trang khong tang dan thi loi.
        with self.assertRaises(GapError):
            self.mirror.apply_feed_page(
                [{"seq": latest + 7, "at": now_iso(), "kind": "message",
                  "msg_id": "m-a1b2c3d4e598",
                  "record": {"kind": "hoi", "body": "x", "room": "chung"}},
                 {"seq": latest + 6, "at": now_iso(), "kind": "message",
                  "msg_id": "m-a1b2c3d4e597",
                  "record": {"kind": "hoi", "body": "y", "room": "chung"}}],
                latest + 7, 1)

    def test_03_trung_lap_khong_ghi_them(self):
        sync_from_store(self.mirror, self.pc_store)
        before = self.mirror.counts()
        items, latest, floor = self.pc_store.get_feed(0, 100000)
        result = self.mirror.apply_feed_page(items, latest, floor)
        self.assertEqual(result["applied"], 0)
        self.assertEqual(result["duplicates"], len(items))
        self.assertEqual(self.mirror.counts(), before)

    def test_04_tombstone_task_archived(self):
        """Feed task_archived xoa viec khoi tasks_state."""
        sync_from_store(self.mirror, self.pc_store)
        t3 = self.seed["t3"]["task_id"]
        self.assertIn(t3, self.mirror.load_tasks())
        latest = self.mirror.max_seq()
        result = self.mirror.apply_feed_page(
            [{"seq": latest + 1, "at": now_iso(), "kind": "task_archived",
              "task_id": t3, "record": {}}], latest + 1, 1)
        self.assertEqual(result["applied"], 1)
        self.assertNotIn(t3, self.mirror.load_tasks())

    def test_05_failover_can_lenh(self):
        """Khong lenh -> tu choi; co lenh + probe DOWN -> LEADER."""
        sync_from_store(self.mirror, self.pc_store)
        atomic_write_json(PROBE_STATE_PATH, {
            "boot_id": boot_id(), "consec_fail": 6, "consec_ok": 0,
            "conclusion": "DOWN", "conclusion_at": now_iso(),
            "last_probe_at": now_iso(), "last_latest_seq": 5})
        no_order = do_failover()
        self.assertFalse(no_order["ok"])
        self.assertIn("lenh ro", no_order["error"])
        result = do_failover(confirm="Chu nhan lenh test: PC tat, cho hub phu len")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["mode"], "LEADER")
        self.assertEqual(result["epoch"], 1)
        from standby_common import read_mode_state
        self.assertEqual(read_mode_state()["mode"], "LEADER")

    def test_06_failover_tu_choi_khi_probe_up(self):
        sync_from_store(self.mirror, self.pc_store)
        atomic_write_json(PROBE_STATE_PATH, {
            "boot_id": boot_id(), "consec_fail": 0, "consec_ok": 3,
            "conclusion": "UP", "conclusion_at": now_iso(),
            "last_probe_at": now_iso(), "last_latest_seq": 5})
        result = do_failover(confirm="lenh test")
        self.assertFalse(result["ok"])
        self.assertIn("chua ket luan PC TAT", result["error"])

    def test_07_full_scenario_failover_failback(self):
        """Kich ban day du: sync -> LEADER -> ghi -> failback -> khop 100%."""
        sync_from_store(self.mirror, self.pc_store)
        pc_events_before = len(feed_items_normalized(self.pc_store))
        atomic_write_json(PROBE_STATE_PATH, {
            "boot_id": boot_id(), "consec_fail": 6, "consec_ok": 0,
            "conclusion": "DOWN", "conclusion_at": now_iso(),
            "last_probe_at": now_iso(),
            "last_latest_seq": self.pc_store.latest_seq()})
        result = do_failover(confirm="Chu nhan lenh test full scenario")
        self.assertTrue(result["ok"], result)
        base_seq = result["base_seq"]
        # Ghi vai event tren phu (store that leader).
        leader_store = center_store.CenterStore(LEADER_ROOT)
        t4, dup = leader_store.create_task(
            "muse-chinh", "Viet chuong 9", "Noi dung C9", "viet",
            ["muse-1996"], "2027-06-01T00:00:00+07:00", "ck-sim-leader-t4")
        self.assertFalse(dup)
        leader_store.change_status(t4["task_id"], "da-nhan", "muse-1996",
                                   "assigned_to", "", "ck-sim-leader-s1")
        leader_store.append_message(
            "muse-chinh", "hoi", None, t4["task_id"],
            "Hoi ve C9", "m-a1b2c3d4e510", room="chung",
            client_key="ck-sim-leader-m1")
        leader_meta = leader_store.save_file(
            "muse-chinh", "leader-note.txt", b"file tren hub phu")
        leader_store.append_message(
            "muse-chinh", "hoi", None, None, "File tu hub phu",
            "m-a1b2c3d4e511", file_id=leader_meta["file_id"],
            room="chung", client_key="ck-sim-leader-m2")
        # Dong bo event leader ve mirror (nhu standby_hub lam).
        since = self.mirror.max_seq()
        items, latest, _floor = leader_store.get_feed(since, 100)
        applied = self.mirror.apply_feed_page(
            items, latest, 0, origin_hub=HUB_ID_STANDBY)
        self.assertGreater(applied["applied"], 0)
        for item in items:
            record = item.get("record") or {}
            meta = record.get("file")
            if isinstance(meta, dict) and meta.get("file_id"):
                fid = meta["file_id"]
                if self.mirror.get_file_meta(fid) is None:
                    src = leader_store.file_bytes_path(fid)
                    self.mirror.write_file(fid, meta,
                                           Path(src).read_bytes())
        delta = compute_delta(self.mirror, base_seq)
        self.assertGreater(len(delta), 0)
        plan = plan_replay(self.mirror, delta)
        self.assertEqual(plan["unreplayable"], [])
        self.assertGreater(plan["ops"].__len__(), 0)
        # Dry-run truoc: khong doi mode, khong POST.
        dry = do_failback(live=False,
                          target=LocalStoreTarget(self.pc_store),
                          reader=LocalPCReader(self.pc_store))
        self.assertEqual(dry["verdict"], "DRY-RUN", dry)
        from standby_common import read_mode_state
        self.assertEqual(read_mode_state()["mode"], "LEADER")
        # Live: day that ve PC gia + kiem chung + ha cap.
        def local_realign(_config, _mirror, dry_run=False):
            # Xoa mirror, keo lai toan bo tu PC gia (thay cho HTTP).
            for name in ("events.jsonl", "tasks_state.json",
                         "seen_derived.json"):
                try:
                    (Path(TMP_HOME) / "workspace" / "multibot-runtime"
                     / "standby" / "mirror" / name).unlink()
                except FileNotFoundError:
                    pass
            for path in (Path(TMP_HOME) / "workspace" / "multibot-runtime"
                         / "standby" / "mirror" / "files").glob("f-*"):
                path.unlink()
            fresh = StandbyMirror()
            sync_from_store(fresh, self.pc_store)
            return {"error": None, "events_applied": fresh.counts()["events"]}
        import standby_failback
        orig = standby_failback.do_failback
        # Goi truc tiep voi realign_fn rieng qua monkeypatch tam.
        import standby_sync
        orig_full = standby_sync.full_resync
        standby_sync.full_resync = local_realign
        try:
            live = do_failback(
                live=True,
                target=LocalStoreTarget(self.pc_store),
                reader=LocalPCReader(self.pc_store))
        finally:
            standby_sync.full_resync = orig_full
        self.assertEqual(live["verdict"], "VERIFIED", live)
        self.assertEqual(read_mode_state()["mode"], "STANDBY")
        # Doi chieu cuoi: dem + hash + rebuild khop 100%.
        pc_items = feed_items_normalized(self.pc_store)
        mirror_hash, counts = self.mirror.compute_snapshot_hash()
        pc_hash = snapshot_hash(pc_items, file_list_from_store(self.pc_store))
        self.assertEqual(counts["events"], len(pc_items))
        self.assertEqual(counts["tasks"], len(self.pc_store.list_tasks()))
        self.assertEqual(counts["latest_seq"], self.pc_store.latest_seq())
        self.assertEqual(mirror_hash, pc_hash)
        # Rebuild tren ban sao: 0 repair, tasks khop.
        _store, report = self.mirror.build_leader_root(self.tmp / "verify-root")
        self.assertEqual(report["rebuild"]["orphan_repaired"], 0)
        self.assertEqual(report["rebuild"]["tag_repaired"], 0)
        # PC co du event leader: T4 + tin + file. Luu y: replay qua
        # receiver cap task_id MOI tren PC (khong giu id goc) nen
        # doi chieu qua task_map trong report.
        pc_t4_id = live["task_map"][t4["task_id"]]
        self.assertNotEqual(pc_t4_id, t4["task_id"])
        got_t4 = self.pc_store.get_task(pc_t4_id)
        self.assertIsNotNone(got_t4)
        self.assertEqual(got_t4["status"], "da-nhan")
        self.assertEqual(got_t4["title"], "Viet chuong 9")
        self.assertGreater(self.pc_store.latest_seq(), pc_events_before)

    def test_08_failback_blocked_khi_co_archive(self):
        """Delta co task_archived -> BLOCKED, giu LEADER (fail-closed)."""
        sync_from_store(self.mirror, self.pc_store)
        atomic_write_json(PROBE_STATE_PATH, {
            "boot_id": boot_id(), "consec_fail": 6, "consec_ok": 0,
            "conclusion": "DOWN", "conclusion_at": now_iso(),
            "last_probe_at": now_iso(),
            "last_latest_seq": self.pc_store.latest_seq()})
        result = do_failover(confirm="lenh test archive")
        self.assertTrue(result["ok"], result)
        latest = self.mirror.max_seq()
        t1 = self.seed["t1"]["task_id"]
        self.mirror.apply_feed_page(
            [{"seq": latest + 1, "at": now_iso(), "kind": "task_archived",
              "task_id": t1, "record": {}}], latest + 1, 1,
            origin_hub=HUB_ID_STANDBY)
        live = do_failback(live=True,
                           target=LocalStoreTarget(self.pc_store),
                           reader=LocalPCReader(self.pc_store))
        self.assertEqual(live["verdict"], "BLOCKED", live)
        from standby_common import read_mode_state
        self.assertEqual(read_mode_state()["mode"], "LEADER")

    def test_09_replay_lan_2_chi_duplicate(self):
        """Day lai delta lan 2: khong sinh event moi (dedupe)."""
        sync_from_store(self.mirror, self.pc_store)
        atomic_write_json(PROBE_STATE_PATH, {
            "boot_id": boot_id(), "consec_fail": 6, "consec_ok": 0,
            "conclusion": "DOWN", "conclusion_at": now_iso(),
            "last_probe_at": now_iso(),
            "last_latest_seq": self.pc_store.latest_seq()})
        self.assertTrue(do_failover(confirm="lenh test replay 2")["ok"])
        leader_store = center_store.CenterStore(LEADER_ROOT)
        t4, _ = leader_store.create_task(
            "muse-chinh", "Viec lap", "Noi dung", "viet",
            ["muse-1996"], "2027-06-01T00:00:00+07:00", "ck-sim-dup-t4")
        since = self.mirror.max_seq()
        items, latest, _f = leader_store.get_feed(since, 100)
        self.mirror.apply_feed_page(items, latest, 0,
                                    origin_hub=HUB_ID_STANDBY)
        from standby_failback import execute_replay
        from standby_common import read_mode_state as _rms
        base_seq = _rms()["base_seq"]
        delta = compute_delta(self.mirror, base_seq)
        plan = plan_replay(self.mirror, delta)
        target = LocalStoreTarget(self.pc_store)
        log1, _fm1, failed1, _tm1 = execute_replay(target, plan, self.mirror)
        self.assertEqual(failed1, [])
        events_after_first = self.pc_store.latest_seq()
        self.assertGreater(events_after_first, 12)
        # Lan 2: moi op deu duplicate hoac ok, khong them seq.
        log2, _fm2, failed2, _tm2 = execute_replay(target, plan, self.mirror)
        self.assertEqual(failed2, [])
        self.assertEqual(self.pc_store.latest_seq(), events_after_first)
        self.assertTrue(all(e.get("duplicate") for e in log2
                            if e.get("op") in ("create", "message")))

    def test_10_probe_nguong_6_loi_3_ok(self):
        """Prober: 6 loi lien tuc -> DOWN; 3 ok -> UP; stale -> reset."""
        import probe_pc
        from datetime import datetime, timedelta
        # Gia lap server UP: root 404, health 200.
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        class FakeGW(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                if self.path == "/v1/center/muse-chinh/health":
                    body = json.dumps({"latest_seq": 42}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGW)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        fake_config = {"endpoint": "http://127.0.0.1:%d" % port,
                       "fetch_secret": "x", "via_proxy": False,
                       "account_id": "muse-chinh"}
        try:
            res = probe_pc.probe_once(fake_config)
            self.assertTrue(res["up_now"])
            # Tat server -> 6 probe loi lien tuc moi DOWN.
            server.shutdown()
            server.server_close()
            state = None
            for _ in range(5):
                res = probe_pc.probe_once(fake_config)
                self.assertTrue(res["down_now"])
                state = probe_pc.update_state(res)
                self.assertNotEqual(state["conclusion"], "DOWN")
            res = probe_pc.probe_once(fake_config)
            state = probe_pc.update_state(res)
            self.assertEqual(state["conclusion"], "DOWN")
            self.assertEqual(state["consec_fail"], 6)
            # Stale (>15 phut): reset bo dem, khong DOWN o probe dau.
            old = dict(state)
            old["last_probe_at"] = (
                datetime.now().astimezone()
                - timedelta(minutes=20)).isoformat()
            old["consec_fail"] = 5
            atomic_write_json(PROBE_STATE_PATH, old)
            res = probe_pc.probe_once(fake_config)
            state = probe_pc.update_state(res)
            self.assertEqual(state["consec_fail"], 1)
            self.assertNotEqual(state["conclusion"], "DOWN")
        finally:
            try:
                server.shutdown()
            except Exception:
                pass

    def test_11_hub_post_503_khi_standby_200_khi_leader(self):
        """Hub phu: POST tra 503 o STANDBY, 200 o LEADER (localhost)."""
        import standby_hub
        from standby_common import read_mode_state
        sync_from_store(self.mirror, self.pc_store)
        hub = standby_hub.StandbyHub()
        handler = standby_hub.make_handler(hub)
        from http.server import ThreadingHTTPServer
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            headers = {"Authorization": "Bearer fake-push-secret-test-only",
                       "Content-Type": "application/json"}
            payload = json.dumps({
                "title": "Viec qua hub", "body": "B", "kind": "viet",
                "assigned_to": ["muse-1996"], "due_at": "2027-06-01T00:00:00+07:00",
                "client_key": "ck-sim-hub-1"})
            conn.request("POST", "/v1/center/muse-chinh/tasks",
                         body=payload, headers=headers)
            resp = conn.getresponse()
            self.assertEqual(resp.status, 503)
            self.assertIn("standby_read_only", resp.read().decode())
            # GET feed van 200 o STANDBY.
            conn.request("GET", "/v1/center/muse-chinh/feed?since=0&limit=5",
                         headers={"Authorization":
                                  "Bearer fake-fetch-secret-test-only"})
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode())
            self.assertGreater(len(data["events"]), 0)
            # GET danh sach viec + 1 viec: 200 o STANDBY; id la -> 404.
            # POST sai secret (fetch thay cho push) -> 401.
            from standby_common import load_muse_config as _load_cfg
            fetch_auth = {"Authorization":
                          "Bearer " + _load_cfg()["fetch_secret"]}
            conn.request("GET", "/v1/center/muse-chinh/tasks",
                         headers=fetch_auth)
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode())
            self.assertEqual(data["count"], 3)
            self.assertEqual(
                {t["task_id"] for t in data["tasks"]},
                {self.seed["t1"]["task_id"], self.seed["t2"]["task_id"],
                 self.seed["t3"]["task_id"]})
            conn.request("GET", "/v1/center/muse-chinh/tasks/%s"
                         % self.seed["t1"]["task_id"], headers=fetch_auth)
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode())
            self.assertEqual(data["task"]["title"], "Viet chuong 1")
            conn.request("GET", "/v1/center/muse-chinh/tasks/khong-co",
                         headers=fetch_auth)
            resp = conn.getresponse()
            self.assertEqual(resp.status, 404)
            resp.read()
            bad_auth = {"Authorization":
                        "Bearer " + _load_cfg()["fetch_secret"],
                        "Content-Type": "application/json"}
            conn.request("POST", "/v1/center/muse-chinh/tasks",
                         body=payload, headers=bad_auth)
            resp = conn.getresponse()
            self.assertEqual(resp.status, 401)
            resp.read()
            # Flip LEADER (build leader root truoc) -> POST 200.
            self.mirror.build_leader_root(LEADER_ROOT)
            write_mode_state("LEADER", 1, "test", "test hub leader")
            conn.request("POST", "/v1/center/muse-chinh/tasks",
                         body=payload, headers=headers)
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200, resp.read().decode())
            conn.close()
        finally:
            server.shutdown()
            server.server_close()

    def test_12_race_hai_luong_cung_ghi(self):
        """2 luong cung apply 1 trang: 1 ap, 1 trung — khong mat/khong doi."""
        sync_from_store(self.mirror, self.pc_store)
        items, latest, floor = self.pc_store.get_feed(0, 100000)
        results = []
        errors = []
        def worker():
            try:
                results.append(self.mirror.apply_feed_page(
                    items, latest, floor))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        applied = sorted(r["applied"] for r in results)
        self.assertEqual(applied, [0, 0])  # da sync truoc nen ca 2 deu trung
        # Append dong loat vao transitions: du 100 dong, JSON hop le.
        def appender(n):
            for i in range(50):
                append_jsonl(
                    Path(TMP_HOME) / "workspace" / "multibot-runtime"
                    / "standby" / "state" / "race.jsonl",
                    {"n": n, "i": i})
        ta = threading.Thread(target=appender, args=(1,))
        tb = threading.Thread(target=appender, args=(2,))
        ta.start()
        tb.start()
        ta.join(timeout=10)
        tb.join(timeout=10)
        rows = (Path(TMP_HOME) / "workspace" / "multibot-runtime"
                / "standby" / "state" / "race.jsonl").read_text().strip().split("\n")
        self.assertEqual(len(rows), 100)
        for row in rows:
            json.loads(row)

    def test_14_build_leader_bo_qua_seen_at(self):
        """seen_at la read-receipt tu seen_state PC-local: rebuild ve
        None la dung cua store, cua build LEADER khong tinh truong
        nay (ghi ro seen_at_reset), viec/tin/file van khop 100%."""
        sync_from_store(self.mirror, self.pc_store)
        tasks = self.mirror.load_tasks()
        t1 = self.seed["t1"]["task_id"]
        tasks[t1]["seen_at"] = "2026-12-07T12:55:07.895989+07:00"
        atomic_write_json(
            Path(TMP_HOME) / "workspace" / "multibot-runtime"
            / "standby" / "mirror" / "tasks_state.json",
            {"version": 1, "tasks": tasks})
        store, report = self.mirror.build_leader_root(LEADER_ROOT)
        self.assertEqual(report["seen_at_reset"], 1)
        self.assertEqual(report["tasks"], 3)
        self.assertEqual(report["events"],
                         len(self.mirror.load_events()))
        rebuilt = store.list_tasks()
        t1_after = rebuilt[t1]
        self.assertIsNone(t1_after.get("seen_at"))
        self.assertEqual(t1_after.get("status"), "da-bao-xong")

    def test_15_failback_sau_thao_tac_1_4_0(self):
        """P1-2: failover -> sua tieu de/han + xoa mem + khoi phuc tren
        LEADER -> failback --live phai VERIFIED (3 route receiver moi)."""
        sync_from_store(self.mirror, self.pc_store)
        atomic_write_json(PROBE_STATE_PATH, {
            "boot_id": boot_id(), "consec_fail": 6, "consec_ok": 0,
            "conclusion": "DOWN", "conclusion_at": now_iso(),
            "last_probe_at": now_iso(),
            "last_latest_seq": self.pc_store.latest_seq()})
        result = do_failover(confirm="lenh test 1.4.0")
        self.assertTrue(result["ok"], result)
        base_seq = result["base_seq"]
        leader_store = center_store.CenterStore(LEADER_ROOT)
        t2 = self.seed["t2"]["task_id"]
        t3 = self.seed["t3"]["task_id"]
        # 1. Sua tieu de + han viec t2 (assigned_from=owner).
        task, dup = leader_store.update_task(
            t2, "owner", "owner",
            {"title": "Kiem chuong 2 (sua)",
             "due_at": "2027-07-01T00:00:00+07:00"},
            note=None, client_key="ck-sim-leader-u1")
        self.assertFalse(dup)
        self.assertEqual(task["title"], "Kiem chuong 2 (sua)")
        # 2. Xoa mem t3 roi 3. khoi phuc t3.
        task, dup = leader_store.delete_task(
            t3, "muse-chinh", "assigned_from", "Ly do xoa thu",
            client_key="ck-sim-leader-d1")
        self.assertFalse(dup)
        self.assertEqual(task["status"], "da-xoa")
        task, dup = leader_store.restore_task(
            t3, "muse-chinh", "assigned_from", note="Khoi phuc thu",
            client_key="ck-sim-leader-r1")
        self.assertFalse(dup)
        self.assertEqual(task["status"], "moi")
        # Dong bo event leader ve mirror.
        since = self.mirror.max_seq()
        items, latest, _floor = leader_store.get_feed(since, 100)
        applied = self.mirror.apply_feed_page(
            items, latest, 0, origin_hub=HUB_ID_STANDBY)
        self.assertGreater(applied["applied"], 0)
        delta = compute_delta(self.mirror, base_seq)
        plan = plan_replay(self.mirror, delta)
        self.assertEqual(plan["unreplayable"], [], plan)
        kinds = sorted(o["op"] for o in plan["ops"])
        self.assertEqual(kinds, ["delete", "restore", "update"])
        self.assertEqual(
            [o["op"] for o in plan["ops"]],
            ["update", "delete", "restore"])
        dry = do_failback(live=False,
                          target=LocalStoreTarget(self.pc_store),
                          reader=LocalPCReader(self.pc_store))
        self.assertEqual(dry["verdict"], "DRY-RUN", dry)
        self.assertEqual(dry["plan"]["updates"], 1)
        self.assertEqual(dry["plan"]["deletes"], 1)
        self.assertEqual(dry["plan"]["restores"], 1)
        from standby_common import read_mode_state
        self.assertEqual(read_mode_state()["mode"], "LEADER")
        # Live: day that ve PC gia + kiem chung + ha cap.
        import standby_sync
        orig_full = standby_sync.full_resync
        standby_sync.full_resync = self._local_realign
        try:
            live = do_failback(
                live=True,
                target=LocalStoreTarget(self.pc_store),
                reader=LocalPCReader(self.pc_store))
        finally:
            standby_sync.full_resync = orig_full
        self.assertEqual(live["verdict"], "VERIFIED", live)
        self.assertEqual(read_mode_state()["mode"], "STANDBY")
        got_t2 = self.pc_store.get_task(t2)
        self.assertEqual(got_t2["title"], "Kiem chuong 2 (sua)")
        self.assertEqual(got_t2["due_at"], "2027-07-01T00:00:00+07:00")
        got_t3 = self.pc_store.get_task(t3)
        self.assertEqual(got_t3["status"], "moi")
        # Replay lan 2: khong loi, trang thai cuoi van dung. Luu y
        # (tuong tac voi sua P2-1 cung ngay): the he dedupe cua
        # delete reset tai task_restored gan nhat (va nguoc lai) nen
        # cap delete->restore chay lai (them 2 event) thay vi
        # duplicate — trang thai cuoi van dung, chi co update la
        # duplicate that. Day la hanh vi dung theo P2-1 (xoa lai
        # cung key sau khoi phuc la yeu cau moi), khong phai loi
        # replay: kiem chung theo trang thai cuoi van dat.
        from standby_failback import execute_replay, verify_on_pc
        log2, _fm2, failed2, _tm2 = execute_replay(
            LocalStoreTarget(self.pc_store), plan, self.mirror)
        self.assertEqual(failed2, [])
        self.assertTrue(all(e.get("duplicate") for e in log2
                            if e.get("op") == "update"))
        self.assertEqual(self.pc_store.get_task(t2)["title"],
                         "Kiem chuong 2 (sua)")
        self.assertEqual(self.pc_store.get_task(t3)["status"], "moi")
        check2 = verify_on_pc(LocalPCReader(self.pc_store), plan, {},
                              self.mirror, live.get("task_map", {}))
        self.assertTrue(check2["ok"], check2)

    def test_16_failback_blocked_co_ten_viec_khi_xoa_han(self):
        """P1-2 (gioi han con lai): xoa han tren LEADER chua co
        sync-import -> BLOCKED, thong bao NEU RO ten viec + thao tac,
        giu LEADER, PC khong doi."""
        sync_from_store(self.mirror, self.pc_store)
        atomic_write_json(PROBE_STATE_PATH, {
            "boot_id": boot_id(), "consec_fail": 6, "consec_ok": 0,
            "conclusion": "DOWN", "conclusion_at": now_iso(),
            "last_probe_at": now_iso(),
            "last_latest_seq": self.pc_store.latest_seq()})
        self.assertTrue(do_failover(confirm="lenh test xoa han")["ok"])
        from standby_common import read_mode_state
        base_seq = read_mode_state()["base_seq"]
        leader_store = center_store.CenterStore(LEADER_ROOT)
        t2 = self.seed["t2"]["task_id"]
        leader_store.delete_task(t2, "owner", "owner", "Xoa de test",
                                 client_key="ck-sim-leader-d2")
        leader_store.hard_delete_task(t2, "owner", reason="Xoa han test")
        self.assertIsNone(leader_store.get_task(t2))
        since = self.mirror.max_seq()
        items, latest, _floor = leader_store.get_feed(since, 100)
        applied = self.mirror.apply_feed_page(
            items, latest, 0, origin_hub=HUB_ID_STANDBY)
        self.assertGreater(applied["applied"], 0)
        delta = compute_delta(self.mirror, base_seq)
        plan = plan_replay(self.mirror, delta)
        self.assertEqual(len(plan["unreplayable"]), 1)
        self.assertEqual(plan["unreplayable"][0]["kind"],
                         "task_archived")
        self.assertIn("Kiem chuong 2",
                      plan["unreplayable"][0]["reason"])
        self.assertIn("xoa han", plan["unreplayable"][0]["reason"])
        live = do_failback(live=True,
                           target=LocalStoreTarget(self.pc_store),
                           reader=LocalPCReader(self.pc_store))
        self.assertEqual(live["verdict"], "BLOCKED", live)
        self.assertIn("Kiem chuong 2", live["error"])
        self.assertIn("xoa han", live["error"])
        self.assertEqual(read_mode_state()["mode"], "LEADER")
        # Khong replay nua voi: PC van giu viec cu.
        self.assertEqual(self.pc_store.get_task(t2)["status"], "moi")

    def test_17_hub_health_khong_dem_da_xoa(self):
        """P2-4: /health dem open_tasks, viec da-xoa khong tinh."""
        import standby_hub
        sync_from_store(self.mirror, self.pc_store)
        hub = standby_hub.StandbyHub()
        handler = standby_hub.make_handler(hub)
        from http.server import ThreadingHTTPServer
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            headers = {"Authorization":
                       "Bearer fake-fetch-secret-test-only"}
            conn.request("GET", "/v1/center/muse-chinh/health",
                         headers=headers)
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode())
            self.assertEqual(data["open_tasks"], 3)
            # Danh dau 1 viec da-xoa trong mirror roi doc lai.
            mirror_dir = (Path(TMP_HOME) / "workspace" / "multibot-runtime"
                          / "standby" / "mirror")
            tasks = self.mirror.load_tasks()
            t3 = self.seed["t3"]["task_id"]
            tasks[t3]["status"] = "da-xoa"
            atomic_write_json(mirror_dir / "tasks_state.json",
                              {"version": 1, "tasks": tasks})
            conn.request("GET", "/v1/center/muse-chinh/health",
                         headers=headers)
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode())
            self.assertEqual(data["open_tasks"], 2)
            conn.close()
        finally:
            server.shutdown()
            server.server_close()

    def test_18_failback_owner_qua_http_receiver_that(self):
        """PB2-1: failover -> thao tac tren viec do owner tao + viec
        giao tu tai khoan khac + xac nhan cua owner tren LEADER ->
        failback --live qua HTTP receiver THAT phai VERIFIED.
        Kich ban y probe_http_owner.py + probe_status_owner.py cua
        phan bien dot 2 (mini-receiver cua probe chi dong bang
        receiver cu; day chay code receiver that)."""
        sync_from_store(self.mirror, self.pc_store)
        # Them viec giao tu muse-1996 (truoc failover) de kiem ca
        # truong hop viec cua tai khoan khac hub bi owner sua.
        t5, _ = self.pc_store.create_task(
            "muse-1996", "Viec cua 1996", "Noi dung 1996", "viet",
            ["muse-chinh"], "2027-06-01T00:00:00+07:00", "ck-sim-t5")
        sync_from_store(self.mirror, self.pc_store)
        atomic_write_json(PROBE_STATE_PATH, {
            "boot_id": boot_id(), "consec_fail": 6, "consec_ok": 0,
            "conclusion": "DOWN", "conclusion_at": now_iso(),
            "last_probe_at": now_iso(),
            "last_latest_seq": self.pc_store.latest_seq()})
        result = do_failover(confirm="lenh test PB2-1 http")
        self.assertTrue(result["ok"], result)
        base_seq = result["base_seq"]
        leader_store = center_store.CenterStore(LEADER_ROOT)
        t1 = self.seed["t1"]["task_id"]
        t2 = self.seed["t2"]["task_id"]
        t3 = self.seed["t3"]["task_id"]
        # 1. Owner tao viec moi tren LEADER.
        t4, dup = leader_store.create_task(
            "owner", "Viec moi do owner", "Noi dung moi", "viet",
            ["muse-1996"], "2027-06-01T00:00:00+07:00",
            "ck-sim-leader-t4-owner")
        self.assertFalse(dup)
        # 2. Owner sua tieu de + han viec t2 (assigned_from=owner).
        task, dup = leader_store.update_task(
            t2, "owner", "owner",
            {"title": "Kiem chuong 2 (sua)",
             "due_at": "2027-07-01T00:00:00+07:00"},
            note=None, client_key="ck-sim-leader-u1-http")
        self.assertFalse(dup)
        self.assertEqual(task["title"], "Kiem chuong 2 (sua)")
        # 3. Owner sua viec t5 (assigned_from=muse-1996).
        task, dup = leader_store.update_task(
            t5["task_id"], "owner", "owner",
            {"title": "Viec cua 1996 (owner sua)"},
            note=None, client_key="ck-sim-leader-u2-http")
        self.assertFalse(dup)
        # 4. Xoa mem + khoi phuc t3 (muse-chinh, doi chung).
        task, dup = leader_store.delete_task(
            t3, "muse-chinh", "assigned_from", "Ly do xoa thu",
            client_key="ck-sim-leader-d1-http")
        self.assertFalse(dup)
        self.assertEqual(task["status"], "da-xoa")
        task, dup = leader_store.restore_task(
            t3, "muse-chinh", "assigned_from", note="Khoi phuc thu",
            client_key="ck-sim-leader-r1-http")
        self.assertFalse(dup)
        self.assertEqual(task["status"], "moi")
        # 5. Owner xac nhan t1 (da-bao-xong -> da-xac-nhan).
        task, dup = leader_store.change_status(
            t1, "da-xac-nhan", "owner", "owner", "Xac nhan xong",
            "ck-sim-leader-s1-http")
        self.assertFalse(dup)
        self.assertEqual(task["status"], "da-xac-nhan")
        # Dong bo event leader ve mirror.
        since = self.mirror.max_seq()
        items, latest, _floor = leader_store.get_feed(since, 100)
        applied = self.mirror.apply_feed_page(
            items, latest, 0, origin_hub=HUB_ID_STANDBY)
        self.assertGreater(applied["applied"], 0)
        delta = compute_delta(self.mirror, base_seq)
        plan = plan_replay(self.mirror, delta)
        self.assertEqual(plan["unreplayable"], [], plan)
        server, port = self._start_real_receiver()
        try:
            cfg = self._http_receiver_config(port)
            # Doi chung am: "owner" lam tai khoan tren URL van 404
            # (sua khong phai bang cach nhan "owner" lam account).
            status, body = self._post_json(
                port, "/v1/center/owner/tasks/%s/update" % t2,
                {"title": "Khong duoc", "client_key": "ck-neg-1"},
                secret=cfg["push_secret"])
            self.assertEqual(status, 404, body)
            self.assertEqual(body.get("error"), "not_found")
            # Marker replay voi actor sai mau -> 400 bad_replay_actor.
            status, body = self._post_json(
                port, "/v1/center/muse-chinh/tasks/%s/update" % t2,
                {"title": "Khong duoc", "client_key": "ck-neg-2",
                 "replay": {"seq": 1, "actor": "KHONG-CO"}},
                secret=cfg["push_secret"])
            self.assertEqual(status, 400, body)
            self.assertEqual(body.get("error"), "bad_replay_actor")
            # Marker voi actor dung mau nhung khong lien quan viec ->
            # 403 not_assignee (nhu request thuong cua account la).
            status, body = self._post_json(
                port, "/v1/center/muse-chinh/tasks/%s/update" % t2,
                {"title": "Khong duoc", "client_key": "ck-neg-3",
                 "replay": {"seq": 1, "actor": "khong-co"}},
                secret=cfg["push_secret"])
            self.assertEqual(status, 403, body)
            self.assertEqual(body.get("code"), "not_assignee")
            import standby_sync
            orig_full = standby_sync.full_resync
            standby_sync.full_resync = self._local_realign
            try:
                live = do_failback(
                    live=True,
                    target=HttpReceiverTarget(cfg),
                    reader=LocalPCReader(self.pc_store),
                    config=cfg)
            finally:
                standby_sync.full_resync = orig_full
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(live["verdict"], "VERIFIED", live)
        from standby_common import read_mode_state
        self.assertEqual(read_mode_state()["mode"], "STANDBY")
        got_t2 = self.pc_store.get_task(t2)
        self.assertEqual(got_t2["title"], "Kiem chuong 2 (sua)")
        self.assertEqual(got_t2["due_at"], "2027-07-01T00:00:00+07:00")
        got_t5 = self.pc_store.get_task(t5["task_id"])
        self.assertEqual(got_t5["title"], "Viec cua 1996 (owner sua)")
        got_t3 = self.pc_store.get_task(t3)
        self.assertEqual(got_t3["status"], "moi")
        got_t1 = self.pc_store.get_task(t1)
        self.assertEqual(got_t1["status"], "da-xac-nhan")
        pc_t4_id = live["task_map"][t4["task_id"]]
        got_t4 = self.pc_store.get_task(pc_t4_id)
        self.assertEqual(got_t4["title"], "Viec moi do owner")
        self.assertEqual(got_t4["assigned_from"], "owner")
        # Khong co op nao loi trong replay log.
        for entry in live["replay_log"]:
            self.assertTrue(entry.get("ok"), entry)

    def test_19_failback_due_qua_han_qua_http(self):
        """PB2-2: han dat 'sau 3 giay' tren LEADER, ngu 4 giay roi
        failback --live qua HTTP receiver that phai VERIFIED, PC giu
        dung han cu (da o qua khu) — nhu probe_due_past.py."""
        from datetime import datetime, timedelta, timezone
        import time
        sync_from_store(self.mirror, self.pc_store)
        atomic_write_json(PROBE_STATE_PATH, {
            "boot_id": boot_id(), "consec_fail": 6, "consec_ok": 0,
            "conclusion": "DOWN", "conclusion_at": now_iso(),
            "last_probe_at": now_iso(),
            "last_latest_seq": self.pc_store.latest_seq()})
        result = do_failover(confirm="lenh test PB2-2 http")
        self.assertTrue(result["ok"], result)
        base_seq = result["base_seq"]
        leader_store = center_store.CenterStore(LEADER_ROOT)
        t3 = self.seed["t3"]["task_id"]
        due = (datetime.now(timezone.utc)
               + timedelta(seconds=3)).isoformat()
        task, dup = leader_store.update_task(
            t3, "muse-chinh", "assigned_from", {"due_at": due},
            note=None, client_key="ck-sim-leader-due-past")
        self.assertFalse(dup)
        self.assertEqual(task["due_at"], due)
        time.sleep(4)
        since = self.mirror.max_seq()
        items, latest, _floor = leader_store.get_feed(since, 100)
        applied = self.mirror.apply_feed_page(
            items, latest, 0, origin_hub=HUB_ID_STANDBY)
        self.assertGreater(applied["applied"], 0)
        delta = compute_delta(self.mirror, base_seq)
        plan = plan_replay(self.mirror, delta)
        self.assertEqual([o["op"] for o in plan["ops"]], ["update"])
        self.assertEqual(plan["unreplayable"], [], plan)
        server, port = self._start_real_receiver()
        try:
            cfg = self._http_receiver_config(port)
            import standby_sync
            orig_full = standby_sync.full_resync
            standby_sync.full_resync = self._local_realign
            try:
                live = do_failback(
                    live=True,
                    target=HttpReceiverTarget(cfg),
                    reader=LocalPCReader(self.pc_store),
                    config=cfg)
            finally:
                standby_sync.full_resync = orig_full
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(live["verdict"], "VERIFIED", live)
        for entry in live["replay_log"]:
            self.assertTrue(entry.get("ok"), entry)
        self.assertEqual(self.pc_store.get_task(t3)["due_at"], due)

    def _start_real_receiver(self):
        """Chay receiver_main.py that tren localhost voi root PC gia.

        Ghi secret trung tam gia (chi cho test) cho ca 4 tai khoan
        (fetch+push) — receiver doi push secret that de xac thuc,
        _center_create doi secret cua assignee. Tra (server, port);
        test tu shutdown server trong finally.
        """
        import ipaddress
        from pc.sync_receiver import receiver_main
        secrets_dir = self.pc_root / "secrets"
        secrets_dir.mkdir(parents=True, exist_ok=True)
        for account in ("muse-chinh", "muse-1996", "muse-1992-a",
                        "muse-buikhatnhu"):
            for kind in ("fetch", "push"):
                path = secrets_dir / (
                    "center-%s.%s_secret" % (account, kind))
                path.write_text(
                    "fake-%s-%s-secret-test-only\n" % (account, kind))
                os.chmod(path, 0o600)
        networks = [ipaddress.ip_network("127.0.0.0/8"),
                    ipaddress.ip_network("::1/128")]
        ctx = receiver_main.ReceiverContext(
            self.pc_root, networks, log_fn=lambda msg: None, min_gap=0)
        server = receiver_main.make_server(ctx, "127.0.0.1", 0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever,
                                  daemon=True)
        thread.start()
        return server, port

    def _http_receiver_config(self, port):
        return {"receiver_endpoint": "http://127.0.0.1:%d" % port,
                "push_secret": "fake-muse-chinh-push-secret-test-only",
                "via_proxy": False,
                "endpoint": "http://127.0.0.1:9",
                "fetch_secret": "fake-fetch-secret-test-only"}

    def _post_json(self, port, path, payload, secret=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            headers = {"Content-Type": "application/json"}
            if secret is not None:
                headers["Authorization"] = "Bearer %s" % secret
            conn.request("POST", path, body=json.dumps(payload),
                         headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            try:
                body = json.loads(raw)
            except ValueError:
                body = {"_raw": raw}
            return resp.status, body
        finally:
            conn.close()

    def _local_realign(self, _config, _mirror, dry_run=False):
        # Xoa mirror, keo lai toan bo tu PC gia (thay cho HTTP).
        for name in ("events.jsonl", "tasks_state.json",
                     "seen_derived.json"):
            try:
                (Path(TMP_HOME) / "workspace" / "multibot-runtime"
                 / "standby" / "mirror" / name).unlink()
            except FileNotFoundError:
                pass
        for path in (Path(TMP_HOME) / "workspace" / "multibot-runtime"
                     / "standby" / "mirror" / "files").glob("f-*"):
            path.unlink()
        fresh = StandbyMirror()
        sync_from_store(fresh, self.pc_store)
        return {"error": None, "events_applied": fresh.counts()["events"]}

    def test_13_snapshot_hash_on_dinh(self):
        """Cung tap event, thu tu khac nhau -> cung hash."""
        sync_from_store(self.mirror, self.pc_store)
        events = self.mirror.load_events()
        from pathlib import Path as _Path
        files = []
        for meta_path in sorted(
                (_Path(TMP_HOME) / "workspace" / "multibot-runtime"
                 / "standby" / "mirror" / "files").glob("f-*.meta.json")):
            meta = read_json(meta_path, {}) or {}
            if meta.get("file_id"):
                files.append((meta["file_id"], meta.get("sha256"),
                              meta.get("file_size", 0)))
        h1, _ = self.mirror.compute_snapshot_hash()
        h2 = snapshot_hash(list(reversed(events)), files)
        self.assertEqual(h1, h2)


if __name__ == "__main__":
    unittest.main(verbosity=2)

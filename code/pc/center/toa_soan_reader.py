#!/usr/bin/env python3
"""Logic suy trang thai module Toa soan (ban dau, 06/12/2026). Chi doc: nhan ban chup du lieu da lam giau, tra cau truc hien thi; khong nhap center_store (thiet ke 3.2/3.6)."""

import re
import unicodedata

SLUG_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
PARENT_TITLE_RE = re.compile(r"^TOASOAN ([a-z0-9]+(?:-[a-z0-9]+)*) \| .+")
GATE_TITLE_RE = re.compile(
    r"^TOASOAN ([a-z0-9]+(?:-[a-z0-9]+)*) CONG-(A|B|C)( .*)?$")
GIAN_KHUNG_TITLE_RE = re.compile(
    r"^TOASOAN ([a-z0-9]+(?:-[a-z0-9]+)*) GIAN-KHUNG( .*)?$")
CHAPTER_TITLE_RE = re.compile(
    r"^TOASOAN ([a-z0-9]+(?:-[a-z0-9]+)*) C(\d{3})( .*)?$")
KIEM_LO_TITLE_RE = re.compile(
    r"^TOASOAN ([a-z0-9]+(?:-[a-z0-9]+)*) KIEM-LO-C(\d{3})-C(\d{3})( .*)?$")
BROAD_TASK_RE = re.compile(r"^TOASOAN\b")
TOTAL_RE = re.compile(r"^TONG-CHUONG:\s*(\d+)\s*$", re.M)
CHECK_RESULT_RE = re.compile(
    r"^KET-QUA-KIEM: (DAT|KHONG-DAT)( C(\d{3})(-C(\d{3}))?)?$")
BRIEF_MARKER = "--- BRIEF (khong thuoc noi dung truyen) ---"
CONTINUITY_N_RE = re.compile(r"^CAP-NHAT-DEN-CHUONG:\s*(\d+)\s*$", re.M)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
# Tran ky thuat cua bieu mau Y tuong moi (07/12/2026, ban va 1.3.3):
# truoc day 16, chu nhan nhap 120 chuong bi chan o trinh duyet
# ("Gia tri phai nho hon hoac bang 16"). Nay nang len 200 de bieu
# mau nhan truyen dai (100/120 chuong). Day CHI la tran ky thuat
# cua bieu mau, khong doi chuan chung cua quy trinh toa soan
# (ngoai le ma-dao-vi-mach-100 duoc 100 chuong van giu nguyen).
# Form HTML va kiem tra server deu lay so nay lam chuan duy nhat.
MAX_CHAPTERS = 200
MAX_CHILD_TASKS = 20
TERMINAL_STATUSES = ("da-xac-nhan", "huy", "da-xoa")
GATE_ORDER = ("A", "B", "C")


def slugify(title):
    """Sinh slug tu ten truyen (ke ca ten co dau tieng Viet).

    Quy tac (ho so code 06/12, diem nho 3 cua phieu kiem lai):
    bo dau bang NFKD, 'd' co gach thanh 'd', thuong hoa, moi ky tu
    khong phai chu/so thanh dau gach, gon gach lien tiep, bo gach
    hai dau. Ten khong con ky tu hop le -> 'truyen'.
    """
    text = unicodedata.normalize("NFKD", str(title or ""))
    text = "".join(ch for ch in text
                   if not unicodedata.combining(ch))
    text = text.replace("đ", "d").replace("Đ", "D").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    text = re.sub(r"-{2,}", "-", text)
    return text or "truyen"


def split_brief(text):
    """Tach phan brief khoi noi dung truyen theo dau co dinh.

    Huong da chot (ban va 1.3.1, 07/12/2026, khop quy trinh toa
    soan va skill viet chuong): brief nam DAU file, noi dung
    truyen nam SAU dong phan cach. Tra (truyen, brief); file
    khong co dong phan cach thi toan bo la truyen, brief None;
    file chi co brief (het file ngay sau dong phan cach) thi
    truyen la chuoi rong.
    """
    text = text or ""
    marker = "\n" + BRIEF_MARKER
    index = text.find(marker)
    if index < 0:
        if text.startswith(BRIEF_MARKER):
            return text[len(BRIEF_MARKER):].lstrip("\n"), ""
        return text, None
    return (text[index + len(marker):].lstrip("\n"),
            text[:index].rstrip("\n"))


def _normalize_story_text(text):
    lines = [line.rstrip() for line in (text or "").splitlines()]
    out = []
    blank = False
    for line in lines:
        if not line.strip():
            if blank:
                continue
            blank = True
            out.append("")
        else:
            blank = False
            out.append(line)
    return "\n".join(out).strip()


def _chapter_file_re(slug):
    return re.compile(
        r"^%s-chuong-(\d{3})_v(\d+)_nhap\.md$" % re.escape(slug))


def _final_file_re(slug):
    return re.compile(r"^%s-chuong-(\d{3})_FINAL\.md$" % re.escape(slug))


def _gian_khung_final_re(slug):
    return re.compile(r"^%s-GIAN-KHUNG_FINAL\.md$" % re.escape(slug))


def _any_story_file_name(name):
    """Ten file khop mau file truyen voi bat ky slug nao."""
    if not isinstance(name, str):
        return False
    return bool(
        re.match(r"^[a-z0-9]+(?:-[a-z0-9]+)*-chuong-\d{3}"
                 r"(_v\d+_nhap|_FINAL)\.md$", name)
        or re.match(r"^[a-z0-9]+(?:-[a-z0-9]+)*-GIAN-KHUNG_FINAL\.md$",
                    name)
        or re.match(r"^[a-z0-9]+(?:-[a-z0-9]+)*"
                    r"-(MA-BAM-FINAL|SO-LIEN-TUC)\.md$", name))


def _assignees(task):
    value = (task or {}).get("assigned_to")
    if isinstance(value, list):
        return [a for a in value if isinstance(a, str)]
    if isinstance(value, str) and value:
        return [value]
    return []


def _task_sender(task):
    return (task or {}).get("assigned_from") \
        or (task or {}).get("created_by")


def parse_ledger(text, files_by_id, total):
    """Doc so ma bam. Tra (entries, errors).

    entries: {"chapters": {n: entry}, "gian_khung": entry|None};
    entry: {file_id, file_name, sha256, locked_at, locked_by}.
    Ngu phap chat (thiet ke 3.6): dong trong bo qua; moi dong con
    lai dung 1 trong 2 dang, du 6 cot, ma bam 64 hex thuong,
    file_id khong trung, chuong khong trung/khong vuot tong, ten
    file khop thong tin file cua dung file_id.
    """
    entries = {"chapters": {}, "gian_khung": None}
    errors = []
    seen_file_ids = set()
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = [part.strip() for part in line.split(" | ")]
        if len(parts) != 6:
            errors.append("dong khong du 6 cot: %s" % line[:40])
            continue
        head, file_id, file_name, sha256, locked_at, locked_by = parts
        chapter = None
        match = re.match(r"^CHUONG (\d{3})$", head)
        if match:
            chapter = int(match.group(1))
        elif head != "GIAN-KHUNG":
            errors.append("dau dong la: %s" % head[:40])
            continue
        if not SHA256_RE.match(sha256 or ""):
            errors.append("ma bam sai mau o dong %s" % head)
            continue
        if file_id in seen_file_ids:
            errors.append("trung file_id %s" % file_id)
            continue
        meta = (files_by_id or {}).get(file_id)
        if meta is None or meta.get("file_name") != file_name:
            errors.append("ten file lech thong tin file %s" % file_id)
            continue
        seen_file_ids.add(file_id)
        entry = {"file_id": file_id, "file_name": file_name,
                 "sha256": sha256, "locked_at": locked_at,
                 "locked_by": locked_by}
        if chapter is None:
            if entries["gian_khung"] is not None:
                errors.append("trung dong GIAN-KHUNG")
                continue
            entries["gian_khung"] = entry
        else:
            if total is not None and chapter > total:
                errors.append("chuong %d vuot tong" % chapter)
                continue
            if chapter in entries["chapters"]:
                errors.append("trung chuong %d" % chapter)
                continue
            entries["chapters"][chapter] = entry
    return entries, errors


class _Story:
    def __init__(self, slug, parent):
        self.slug = slug
        self.parent = parent
        self.title = (parent.get("title") or "").split("|", 1)[-1].strip()
        match = TOTAL_RE.search(parent.get("body") or "")
        self.total = int(match.group(1)) if match else None
        self.leader = parent.get("leader_account")
        self.children = []
        self.chapter_tasks = {}
        self.check_tasks = []
        self.gate_tasks = {}
        self.warnings = []
        self.files = []
        self.messages = []


def _analyze(snapshot, include_deleted=False):
    """Suy truyen tu snapshot. Mac dinh (1.5.0, §3.2) truyen co
    slug trong snapshot["deleted_stories"] bi loai khoi `stories`
    (danh sach rieng xem deleted_stories_list). Duong bao ve FINAL
    (locked_file_ids / protected_sets / kiem chan xoa viec) goi
    voi include_deleted=True de tap khoa van bao phu ca truyen
    da xoa — Q3 khong doi theo trang thai xoa mem."""
    tasks = [t for t in (snapshot.get("tasks") or [])
             if isinstance(t, dict)]
    messages = [m for m in (snapshot.get("messages") or [])
                if isinstance(m, dict) and not m.get("deleted")]
    files = [f for f in (snapshot.get("files") or [])
             if isinstance(f, dict)]
    tasks_by_id = {t.get("task_id"): t for t in tasks}
    files_by_id = {f.get("file_id"): f for f in files}
    messages_by_task = {}
    for msg in messages:
        messages_by_task.setdefault(msg.get("task_id"), []).append(msg)
    for group in messages_by_task.values():
        group.sort(key=lambda m: m.get("seq") or 0)

    stories = {}
    unrecognized = []
    parent_candidates = {}
    for task in tasks:
        title = task.get("title") or ""
        match = PARENT_TITLE_RE.match(title)
        if not match:
            continue
        slug = match.group(1)
        if task.get("parent_task_id"):
            unrecognized.append({
                "kind": "task", "task_id": task.get("task_id"),
                "label": title,
                "reason": "viec me khong duoc co viec cha"})
            continue
        if _task_sender(task) != "owner":
            unrecognized.append({
                "kind": "task", "task_id": task.get("task_id"),
                "label": title,
                "reason": "nguoi giao viec me khong phai chu nhan"})
            continue
        parent_candidates.setdefault(slug, []).append(task)
    for slug, group in parent_candidates.items():
        live = [t for t in group
                if t.get("status") not in TERMINAL_STATUSES] or group
        if len(live) > 1:
            for task in live:
                unrecognized.append({
                    "kind": "task", "task_id": task.get("task_id"),
                    "label": task.get("title") or "",
                    "reason": "trung slug %s" % slug})
            continue
        parent = live[0]
        story = _Story(slug, parent)
        if not story.leader:
            story.warnings.append("viec me chua co truong nhom")
        if story.total is None:
            story.warnings.append("thieu TONG-CHUONG trong mo ta viec me")
        stories[slug] = story

    story_task_ids = {}
    for slug, story in stories.items():
        story_task_ids[story.parent.get("task_id")] = slug
    for task in tasks:
        parent_id = task.get("parent_task_id")
        if parent_id in story_task_ids:
            slug = story_task_ids[parent_id]
            story = stories[slug]
            story.children.append(task)
            story_task_ids[task.get("task_id")] = slug
            title = task.get("title") or ""
            chapter_match = CHAPTER_TITLE_RE.match(title)
            kiem_match = KIEM_LO_TITLE_RE.match(title)
            if chapter_match and chapter_match.group(1) == slug:
                number = int(chapter_match.group(2))
                story.chapter_tasks.setdefault(number, []).append(task)
            elif kiem_match and kiem_match.group(1) == slug:
                story.check_tasks.append(task)
            elif GIAN_KHUNG_TITLE_RE.match(title) \
                    and GIAN_KHUNG_TITLE_RE.match(title).group(1) == slug:
                pass
            else:
                unrecognized.append({
                    "kind": "task", "task_id": task.get("task_id"),
                    "label": title,
                    "reason": "viec con sai quy uoc dat ten"})
    for task in tasks:
        title = task.get("title") or ""
        match = GATE_TITLE_RE.match(title)
        if not match:
            continue
        slug, code = match.group(1), match.group(2)
        story = stories.get(slug)
        if story is None:
            unrecognized.append({
                "kind": "task", "task_id": task.get("task_id"),
                "label": title,
                "reason": "viec cong cua truyen chua nhan dien"})
            continue
        reasons = []
        if _task_sender(task) != "owner":
            reasons.append("nguoi giao khong phai chu nhan")
        if _assignees(task) != [story.leader]:
            reasons.append("nguoi nhan khong dung mot truong nhom")
        if reasons:
            unrecognized.append({
                "kind": "task", "task_id": task.get("task_id"),
                "label": title, "reason": "; ".join(reasons)})
            continue
        story.gate_tasks.setdefault(code, []).append(task)
        story_task_ids[task.get("task_id")] = slug

    file_messages = {}
    for msg in messages:
        if msg.get("file_id"):
            file_messages.setdefault(msg["file_id"], []).append(msg)
    for file_id, group in file_messages.items():
        group.sort(key=lambda m: m.get("seq") or 0)
    for item in files:
        file_id = item.get("file_id")
        links = file_messages.get(file_id) or []
        story = None
        for msg in links:
            slug = story_task_ids.get(msg.get("task_id"))
            if slug:
                story = stories[slug]
                break
        if story is not None:
            story.files.append(item)
        elif _any_story_file_name(item.get("file_name")):
            unrecognized.append({
                "kind": "file", "file_id": file_id,
                "label": item.get("file_name") or file_id,
                "reason": "file khop mau truyen nhung chua gan dung "
                          "cay viec"})
    for slug, story in stories.items():
        tree_ids = {story.parent.get("task_id")}
        tree_ids.update(t.get("task_id") for t in story.children)
        for group in story.gate_tasks.values():
            tree_ids.update(t.get("task_id") for t in group)
        story.tree_task_ids = tree_ids
        story.messages = [m for m in messages
                          if m.get("task_id") in tree_ids]
        story.file_messages = file_messages
        story.files_by_id = files_by_id
        story.tasks_by_id = tasks_by_id
    if not include_deleted:
        deleted = snapshot.get("deleted_stories") or {}
        if deleted:
            # (08/12, F5, §14.3) Loc muc "Chua nhan dien" thuoc cay
            # truyen da xoa — truoc khi loai truyen khoi stories
            # (can tree_task_ids con du): (a) task_id trong cay da
            # xoa (bat viec con dat ten sai — van gan vao cay qua
            # parent_task_id); (b) tieu de khop 1 trong 5 regex
            # truyen voi slug da xoa (bat viec cong sai nguoi nhan
            # / viec me khong nhan dien); (c) file ten bat dau bang
            # "<slug>-" cua slug da xoa. Duong khoa FINAL
            # (include_deleted=True) khong loc.
            deleted_ids = set()
            for slug in deleted:
                story = stories.get(slug)
                if story is not None:
                    deleted_ids.update(story.tree_task_ids or set())
            patterns = (PARENT_TITLE_RE, GATE_TITLE_RE,
                        GIAN_KHUNG_TITLE_RE, CHAPTER_TITLE_RE,
                        KIEM_LO_TITLE_RE)

            def _thuoc_cay_da_xoa(entry):
                if entry.get("kind") == "task":
                    if entry.get("task_id") in deleted_ids:
                        return True
                    title = entry.get("label") or ""
                    for pattern in patterns:
                        match = pattern.match(title)
                        if match and match.group(1) in deleted:
                            return True
                    return False
                if entry.get("kind") == "file":
                    label = entry.get("label") or ""
                    return any(label.startswith(slug + "-")
                               for slug in deleted)
                return False

            unrecognized = [entry for entry in unrecognized
                            if not _thuoc_cay_da_xoa(entry)]
        for slug in [s for s in stories if s in deleted]:
            del stories[slug]
    return stories, unrecognized


def _story_files(story):
    """File duoc tinh cua truyen: chua xoa, noi dung con, tin gan
    thuoc cay viec va chua bi xoa."""
    counted = []
    for item in story.files:
        if item.get("deleted") or not item.get("content_exists", True):
            continue
        links = [m for m in story.file_messages.get(
            item.get("file_id")) or []
            if m.get("task_id") in story.tree_task_ids]
        if not links:
            continue
        counted.append(item)
    return counted


def _file_seq(story, item):
    links = [m for m in story.file_messages.get(item.get("file_id"))
             or [] if m.get("task_id") in story.tree_task_ids]
    return links[0].get("seq") or 0 if links else 0


def _ledger_state(story):
    """(ban so chinh thuc, ban moi nhat hong?, tap file_id tung vao
    so hop le)."""
    name = "%s-MA-BAM-FINAL.md" % story.slug
    candidates = []
    for item in _story_files(story):
        if item.get("file_name") != name:
            continue
        links = [m for m in story.file_messages.get(
            item.get("file_id")) or []
            if m.get("task_id") == story.parent.get("task_id")]
        if not links:
            continue
        msg = links[0]
        if msg.get("from_account") not in (story.leader, "owner"):
            continue
        candidates.append((msg.get("seq") or 0, item))
    candidates.sort(key=lambda pair: pair[0])
    official = None
    locked_ids = set()
    latest_broken = False
    for _seq, item in candidates:
        entries, errors = parse_ledger(
            item.get("text"), story.files_by_id, story.total)
        if errors:
            latest_broken = True
            continue
        latest_broken = False
        official = entries
        for entry in entries["chapters"].values():
            locked_ids.add(entry["file_id"])
        if entries["gian_khung"]:
            locked_ids.add(entries["gian_khung"]["file_id"])
    return official, latest_broken, locked_ids


def _gate_states(story):
    states = {}
    warnings = []
    for code in GATE_ORDER:
        group = [t for t in story.gate_tasks.get(code) or []
                 if t.get("status") not in ("huy", "da-xoa")]
        cancelled = [t for t in story.gate_tasks.get(code) or []
                     if t.get("status") in ("huy", "da-xoa")]
        if len(group) > 1:
            states[code] = {"state": "trung-viec-cong",
                            "label": "Trùng việc cổng",
                            "task_id": None, "at": None}
            warnings.append("trung viec cong %s" % code)
            continue
        if not group:
            if cancelled:
                states[code] = {"state": "da-huy",
                                "label": "Đã hủy, cần tạo lại",
                                "task_id": cancelled[-1].get("task_id"),
                                "at": cancelled[-1].get("updated_at")}
            else:
                states[code] = {"state": "chua-toi",
                                "label": "Chưa tới",
                                "task_id": None, "at": None}
            continue
        task = group[0]
        status = task.get("status")
        if status == "da-xac-nhan":
            state, label = "da-duyet", "Đã duyệt"
        elif status == "da-bao-xong":
            state, label = "cho-chu-nhan", "Đang chờ chủ nhân"
        elif status == "dang-lam":
            state, label = "gui-lai-sua", "Gửi lại sửa"
        else:
            state, label = "chua-toi", "Chưa tới"
        states[code] = {"state": state, "label": label,
                        "task_id": task.get("task_id"),
                        "at": task.get("updated_at")}
    passed = {}
    previous_ok = True
    for code in GATE_ORDER:
        approved = states[code]["state"] == "da-duyet"
        if approved and not previous_ok:
            states[code] = dict(states[code], state="lech-cong",
                                label="Lệch cổng")
            warnings.append("cong %s lech thu tu" % code)
            passed[code] = False
        else:
            passed[code] = approved and previous_ok
        previous_ok = passed[code]
    return states, passed, warnings


def _check_results(story, number):
    """Ket qua kiem con hieu luc cho chuong: (ket_qua, xung_dot,
    tung_co_ket_qua, canh_bao)."""
    warnings = []
    covering = []
    for task in story.check_tasks:
        match = KIEM_LO_TITLE_RE.match(task.get("title") or "")
        if not match:
            continue
        low, high = int(match.group(2)), int(match.group(3))
        if low <= number <= high:
            covering.append((task, low, high))
    results = []
    ever = False
    for task, low, high in covering:
        if task.get("status") in ("huy", "da-xoa"):
            continue
        assignees = _assignees(task)
        for msg in story.messages:
            if msg.get("task_id") != task.get("task_id"):
                continue
            first = (msg.get("body") or "").splitlines()[0:1]
            match = CHECK_RESULT_RE.match(first[0].strip()) if first \
                else None
            if not match:
                continue
            ever = True
            if msg.get("from_account") not in assignees:
                warnings.append(
                    "ket qua kiem khong hop le: nguoi gui khong thuoc "
                    "danh sach nguoi nhan viec kiem")
                continue
            scope_low = int(match.group(3)) if match.group(3) else low
            scope_high = int(match.group(5)) if match.group(5) \
                else scope_low
            if not (low <= scope_low and scope_high <= high
                    and scope_low <= number <= scope_high):
                warnings.append(
                    "ket qua kiem khong hop le: pham vi vuot viec kiem")
                continue
            results.append({"result": match.group(1),
                            "seq": msg.get("seq") or 0,
                            "task_id": task.get("task_id"),
                            "msg_seq": msg.get("seq")})
    draft_re = _chapter_file_re(story.slug)
    newest_draft_seq = 0
    for item in _story_files(story):
        match = draft_re.match(item.get("file_name") or "")
        if match and int(match.group(1)) == number:
            newest_draft_seq = max(newest_draft_seq,
                                   _file_seq(story, item))
    live = [r for r in results if r["seq"] >= newest_draft_seq]
    values = {r["result"] for r in live}
    if len(values) > 1:
        return None, True, ever, warnings, live
    if live:
        return live[-1]["result"], False, ever, warnings, live
    return None, False, ever, warnings, live


def _revision_rounds(task):
    rounds = 0
    for entry in (task or {}).get("history") or []:
        if entry.get("from_status") == "da-bao-xong" \
                and entry.get("to_status") == "dang-lam":
            rounds += 1
    return rounds


def _latest_note(task):
    for entry in reversed((task or {}).get("history") or []):
        if entry.get("note"):
            return entry["note"]
    return None


def _chapter_view(story, number, ledger, ledger_broken, gate_passed):
    warnings = []
    tasks = story.chapter_tasks.get(number) or []
    live_tasks = [t for t in tasks
                  if t.get("status") not in ("huy", "da-xoa")]
    cancelled_tasks = [t for t in tasks
                       if t.get("status") in ("huy", "da-xoa")]
    task = live_tasks[0] if live_tasks else None
    if len(live_tasks) > 1:
        warnings.append("trung viec chuong")
    draft_re = _chapter_file_re(story.slug)
    final_re = _final_file_re(story.slug)
    drafts = []
    finals = []
    for item in _story_files(story):
        name = item.get("file_name") or ""
        match = draft_re.match(name)
        if match and int(match.group(1)) == number:
            drafts.append((int(match.group(2)), _file_seq(story, item),
                           item))
            continue
        match = final_re.match(name)
        if match and int(match.group(1)) == number:
            finals.append(item)
    drafts.sort(key=lambda pair: pair[1])
    versions = [pair[0] for pair in drafts]
    if versions != sorted(versions):
        warnings.append("phien ban file lech thu tu tin dinh kem")
    current = drafts[-1][2] if drafts else None
    official_final = None
    if ledger:
        entry = ledger["chapters"].get(number)
        if entry:
            official_final = story.files_by_id.get(entry["file_id"])
    result, conflict, ever_checked, check_warnings, live_results = \
        _check_results(story, number)
    warnings.extend(check_warnings)
    writers = _assignees(task) if task else []
    checkers = []
    for check_task in story.check_tasks:
        match = KIEM_LO_TITLE_RE.match(check_task.get("title") or "")
        if match and int(match.group(2)) <= number <= int(match.group(3)):
            checkers.extend(_assignees(check_task))
    checkers = sorted(set(checkers))
    self_check = bool(set(writers) & set(checkers)) or (
        current is not None
        and current.get("uploaded_by") in checkers)
    if self_check:
        warnings.append("nguoi viet tu kiem")
    sha_match = None
    if official_final is not None and ledger:
        entry = ledger["chapters"][number]
        recomputed = official_final.get("recomputed_sha256")
        stored = official_final.get("sha256")
        if official_final.get("changed"):
            sha_match = False
            warnings.append("file thay doi trong luc doi chieu")
        elif recomputed is None or stored is None:
            sha_match = None
        else:
            sha_match = (recomputed == stored == entry["sha256"])
            if not sha_match:
                warnings.append("ma bam ba phia lech")
    final_matches_draft = None
    if official_final is not None and current is not None:
        final_text, _brief = split_brief(official_final.get("text"))
        draft_text, _brief2 = split_brief(current.get("text"))
        if official_final.get("text") is None \
                or current.get("text") is None:
            final_matches_draft = None
        else:
            final_matches_draft = (
                _normalize_story_text(final_text)
                == _normalize_story_text(draft_text))
            if not final_matches_draft:
                warnings.append("FINAL khac ban da kiem")
    missing = []
    if not task or task.get("status") != "da-xac-nhan":
        missing.append("viec chuong chua xac nhan")
    if result != "DAT" or conflict:
        missing.append("ket qua kiem dat con hieu luc")
    if self_check:
        missing.append("nguoi kiem khac nguoi viet")
    if official_final is None:
        missing.append("ban FINAL chinh thuc theo so ma bam")
    if sha_match is not True:
        missing.append("ma bam ba phia khop")
    if final_matches_draft is not True:
        missing.append("FINAL khop ban nhap da kiem")
    locked = not missing
    has_file = current is not None or bool(finals)
    task_status = task.get("status") if task else None
    returned = task_status == "dang-lam" and _revision_rounds(task) > 0
    covering_open = any(
        t.get("status") not in TERMINAL_STATUSES
        for t in story.check_tasks
        if KIEM_LO_TITLE_RE.match(t.get("title") or "")
        and int(KIEM_LO_TITLE_RE.match(
            t.get("title") or "").group(2)) <= number
        <= int(KIEM_LO_TITLE_RE.match(
            t.get("title") or "").group(3)))
    covering_any = bool(checkers) or any(
        KIEM_LO_TITLE_RE.match(t.get("title") or "")
        and int(KIEM_LO_TITLE_RE.match(
            t.get("title") or "").group(2)) <= number
        <= int(KIEM_LO_TITLE_RE.match(
            t.get("title") or "").group(3))
        for t in story.check_tasks)
    if locked:
        status_key = "da-khoa"
        status_label = "Đã khóa (sổ mới nhất hỏng)" if ledger_broken \
            else "Đã khóa"
    elif official_final is not None or finals:
        status_key, status_label = "co-final-chua-khoa", \
            "Có FINAL, chưa đủ điều kiện khóa"
    elif cancelled_tasks and not live_tasks \
            and all(t.get("status") == "da-xoa"
                    for t in cancelled_tasks):
        status_key, status_label = "viec-bi-xoa", "Việc bị xóa"
    elif cancelled_tasks and not live_tasks:
        status_key, status_label = "viec-bi-huy", "Việc bị hủy"
    elif has_file and not live_tasks:
        status_key, status_label = "thieu-viec-chuong", \
            "Thiếu việc chương"
    elif conflict:
        status_key, status_label = "kiem-xung-dot", "Kiểm xung đột"
    elif result == "DAT" and task_status not in (
            "da-bao-xong", "da-xac-nhan"):
        status_key, status_label = "kiem-dat-cho-bao-xong", \
            "Kiểm đạt, chờ báo xong"
    elif result == "DAT":
        status_key, status_label = "cho-truong-nhom-khoa", \
            "Chờ trưởng nhóm khóa"
    elif ever_checked and result is None and has_file:
        status_key, status_label = "co-ban-moi-cho-kiem-lai", \
            "Có bản mới, chờ kiểm lại"
    elif result == "KHONG-DAT" and not returned:
        status_key, status_label = "kiem-khong-dat", \
            "Kiểm không đạt, chờ trả sửa"
    elif returned:
        status_key, status_label = "cho-sua", "Chờ sửa"
    elif task_status in ("da-bao-xong", "da-xac-nhan") and not has_file:
        status_key, status_label = "thieu-file", "Thiếu file"
    elif has_file and covering_open:
        status_key, status_label = "cho-kiem", "Chờ kiểm"
    elif has_file and not covering_any:
        status_key, status_label = "cho-tao-viec-kiem", \
            "Chờ tạo việc kiểm"
    elif task:
        status_key, status_label = "dang-viet", "Đang viết"
    else:
        status_key, status_label = "chua-bat-dau", "Chưa bắt đầu"
    actions = {
        "cho-tao-viec-kiem": "Truong nhom tao viec kiem",
        "cho-kiem": "Nguoi kiem kiem va gui phieu kem dong ket qua",
        "kiem-khong-dat": "Truong nhom tra sua kem ly do",
        "cho-sua": "Nguoi viet sua",
        "co-ban-moi-cho-kiem-lai": "Nguoi kiem kiem lai ban moi",
        "cho-truong-nhom-khoa": "Truong nhom tai FINAL va cap nhat so",
        "thieu-file": "Nguoi viet tai file chuong dung quy uoc",
        "viec-bi-huy": "Truong nhom tao viec thay the",
        "viec-bi-xoa": "Truong nhom tao viec thay the",
        "thieu-viec-chuong": "Truong nhom tao viec chuong",
        "kiem-xung-dot": "Truong nhom xu ly ket qua kiem xung dot",
        "co-final-chua-khoa": "Bo sung dieu kien khoa con thieu",
    }
    rounds = _revision_rounds(task)
    return {
        "number": number,
        "status_key": status_key,
        "status_label": status_label,
        "locked": locked,
        "missing_conditions": missing,
        "writers": writers,
        "checkers": checkers,
        "check_result": result,
        "check_conflict": conflict,
        "check_task_id": live_results[-1]["task_id"]
        if live_results else None,
        "check_msg_seq": live_results[-1]["msg_seq"]
        if live_results else None,
        "note": _latest_note(task),
        "due_at": task.get("due_at") if task else None,
        "task_id": task.get("task_id") if task else None,
        "current_file": _file_brief(current),
        "final_file": _file_brief(official_final),
        "final_official": official_final is not None,
        "sha_match": sha_match,
        "revision_rounds": rounds,
        "needs_decision": rounds >= 3,
        "action": actions.get(status_key),
        "warnings": warnings,
        "versions": [_file_brief(item) for _v, _s, item in drafts]
        + [_file_brief(item) for item in finals],
    }


def _file_brief(item):
    if not item:
        return None
    sha = item.get("sha256") or ""
    return {"file_id": item.get("file_id"),
            "file_name": item.get("file_name"),
            "sha256": sha,
            "sha_short": sha[:8],
            "uploaded_by": item.get("uploaded_by"),
            "uploaded_at": item.get("uploaded_at"),
            "file_size": item.get("file_size")}


def _continuity(story, highest_locked):
    name = "%s-SO-LIEN-TUC.md" % story.slug
    candidates = []
    for item in _story_files(story):
        if item.get("file_name") != name:
            continue
        match = CONTINUITY_N_RE.search(item.get("text") or "")
        number = int(match.group(1)) if match else 0
        candidates.append((number, _file_seq(story, item), item))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: (pair[0], pair[1]))
    number, _seq, item = candidates[-1]
    return {"n": number,
            "updated_at": item.get("uploaded_at"),
            "text": item.get("text") or "",
            "file_id": item.get("file_id"),
            "stale": number < highest_locked,
            "duplicate_n": len([c for c in candidates
                                if c[0] == number]) > 1}


def _story_view(story, snapshot=None):
    ledger, ledger_broken, story_locked = _ledger_state(story)
    gates, gate_passed, gate_warnings = _gate_states(story)
    warnings = list(story.warnings) + gate_warnings
    if ledger_broken:
        warnings.append("so ma bam moi nhat hong")
    highest_seen = 0
    for number in story.chapter_tasks:
        highest_seen = max(highest_seen, number)
    draft_re = _chapter_file_re(story.slug)
    final_re = _final_file_re(story.slug)
    for item in _story_files(story):
        name = item.get("file_name") or ""
        match = draft_re.match(name) or final_re.match(name)
        if match:
            highest_seen = max(highest_seen, int(match.group(1)))
    total = story.total
    last = total if total is not None else highest_seen
    chapters = []
    locked_count = 0
    highest_locked = 0
    for number in range(1, last + 1):
        view = _chapter_view(story, number, ledger, ledger_broken,
                             gate_passed)
        chapters.append(view)
        if view["locked"]:
            locked_count += 1
            highest_locked = max(highest_locked, number)
    over = []
    if total is not None and highest_seen > total:
        for number in range(total + 1, highest_seen + 1):
            view = _chapter_view(story, number, ledger,
                                 ledger_broken, gate_passed)
            view["warnings"] = view["warnings"] + [
                "vuot tong chuong du kien"]
            over.append(view)
        warnings.append("co chuong vuot tong chuong du kien")
    continuity = _continuity(story, highest_locked)
    if continuity and continuity["stale"]:
        warnings.append(
            "so lien tuc chua cap nhat toi chuong da khoa moi nhat")
    if continuity and continuity["duplicate_n"]:
        warnings.append("trung ban so lien tuc cung moc")
    parent_status = story.parent.get("status")
    if parent_status in TERMINAL_STATUSES and parent_status == "huy":
        status_label = "Đã hủy / Tạm dừng"
    elif gate_passed.get("C"):
        if total is not None and locked_count == total \
                and not ledger_broken and ledger is not None \
                and len(ledger["chapters"]) >= total:
            status_label = "Đã bàn giao"
        else:
            status_label = "Cổng C đã duyệt, còn chương chưa khóa"
    elif gates["C"]["state"] == "cho-chu-nhan":
        status_label = "Chờ cổng C"
    elif gate_passed.get("B"):
        status_label = "Đang viết tiếp"
    elif gates["B"]["state"] == "cho-chu-nhan":
        status_label = "Chờ cổng B"
    elif gate_passed.get("A"):
        status_label = "Đang viết pilot"
    elif gates["A"]["state"] == "cho-chu-nhan":
        status_label = "Chờ cổng A"
    else:
        status_label = "Đang lên giàn khung"
    blockers = []
    for code in GATE_ORDER:
        if gates[code]["state"] == "cho-chu-nhan":
            blockers.append({
                "issue": "Cong %s dang cho chu nhan" % code,
                "holder": "owner",
                "action": "Chu nhan xac nhan hoac tra kem ly do"})
        if gates[code]["state"] in ("trung-viec-cong", "lech-cong",
                                    "da-huy"):
            blockers.append({
                "issue": "Cong %s: %s" % (code, gates[code]["label"]),
                "holder": story.leader,
                "action": "Xu ly viec cong truoc khi tien"})
    for view in chapters + over:
        if view["action"] and view["status_key"] != "da-khoa":
            holder = view["writers"][0] if view["writers"] \
                else story.leader
            if view["status_key"] in ("cho-kiem",
                                      "co-ban-moi-cho-kiem-lai"):
                holder = view["checkers"][0] if view["checkers"] \
                    else story.leader
            blockers.append({
                "issue": "Chuong %03d: %s" % (
                    view["number"], view["status_label"]),
                "holder": holder,
                "action": view["action"]})
        if view["needs_decision"]:
            blockers.append({
                "issue": "Chuong %03d o vong sua thu %d" % (
                    view["number"], view["revision_rounds"]),
                "holder": story.leader,
                "action": "Quyet tiep tuc sua, doi nguoi viet, "
                          "hoac doi huong chuong"})
    open_tasks = [t for t in story.children
                  if t.get("status") not in TERMINAL_STATUSES]
    due_values = [t.get("due_at") for t in open_tasks if t.get("due_at")]
    holders = []
    for task in open_tasks:
        reported = set(task.get("reported_by") or [])
        for account in _assignees(task):
            if account not in reported and account not in holders:
                holders.append(account)
    child_used = len(story.children)
    # (1.5.0, §3.5) delete_blocked CHI DE HIEN THI — reader tu tinh
    # tu snapshot, khong goi store (tranh de quy vao ham khoa FINAL,
    # R2). Kiem chan co hieu luc khi bam xoa van do store lam lai
    # bang _toa_soan_final_blocked_locked trong delete_story.
    delete_blocked = False
    delete_block_reason = None
    if gate_passed.get("C"):
        delete_blocked, delete_block_reason = True, "gate_c"
    elif story_locked:
        delete_blocked, delete_block_reason = True, "final_in_ledger"
    elif snapshot is not None:
        locked_global = locked_file_ids(snapshot)
        parent_file_ids = {
            msg.get("file_id")
            for msgs in (story.file_messages or {}).values()
            for msg in msgs
            if msg.get("task_id") == story.parent.get("task_id")
            and msg.get("file_id")}
        if parent_file_ids & locked_global:
            delete_blocked, delete_block_reason = True, \
                "final_attachment"
    return {
        "slug": story.slug,
        "title": story.title,
        "status_label": status_label,
        "parent_task_id": story.parent.get("task_id"),
        "leader": story.leader,
        "total": total,
        "locked_count": locked_count,
        "progress_label": ("đã khóa %d/%d chương" % (locked_count, total))
        if total is not None else ("đã khóa %d chương" % locked_count),
        "gates": gates,
        "gate_passed": gate_passed,
        "delete_blocked": delete_blocked,
        "delete_block_reason": delete_block_reason,
        "chapters": chapters,
        "over_chapters": over,
        "continuity": continuity,
        "blockers": blockers,
        "warnings": warnings,
        "nearest_due": min(due_values) if due_values else None,
        "holders": holders,
        "child_slots": {"used": child_used, "total": MAX_CHILD_TASKS,
                        "remaining": max(0, MAX_CHILD_TASKS - child_used)},
        "ledger_broken": ledger_broken,
    }


def deleted_stories_list(snapshot):
    """Danh sach truyen da xoa mem (1.5.0, §3.2): doc tu
    snapshot["deleted_stories"] (registry), kem co parent_missing
    khi parent_task_id khong con trong snapshot["tasks"]."""
    registry = snapshot.get("deleted_stories") or {}
    tasks_by_id = {}
    for task in snapshot.get("tasks") or []:
        if isinstance(task, dict) and task.get("task_id"):
            tasks_by_id[task.get("task_id")] = task
    out = []
    for slug in sorted(registry):
        entry = registry.get(slug) or {}
        parent = tasks_by_id.get(entry.get("parent_task_id") or "")
        title = slug
        if parent:
            title = (parent.get("title") or "").split(
                "|", 1)[-1].strip() or slug
        out.append({"slug": slug, "title": title,
                    "deleted_by": entry.get("deleted_by"),
                    "deleted_at": entry.get("deleted_at"),
                    "reason": entry.get("reason"),
                    "parent_task_id": entry.get("parent_task_id"),
                    "parent_missing": parent is None})
    return out


def deleted_story_entry(snapshot, slug):
    """Muc da xoa cua 1 slug, hoac None neu slug khong bi xoa."""
    for entry in deleted_stories_list(snapshot):
        if entry["slug"] == slug:
            return entry
    return None


def list_stories(snapshot):
    stories, unrecognized = _analyze(snapshot)
    views = [_story_view(story, snapshot) for _slug, story in
             sorted(stories.items())]
    return {"stories": views, "unrecognized": unrecognized,
            "deleted_stories": deleted_stories_list(snapshot)}


def build_story_view(snapshot, slug):
    stories, _unrecognized = _analyze(snapshot)
    story = stories.get(slug)
    if story is None:
        return None
    return _story_view(story, snapshot)


def chapter_content(snapshot, slug, number, file_id=None):
    """Noi dung chuong de trang doc: (view, file_item, story_text,
    brief_text) hoac None neu slug/chuong khong ton tai."""
    stories, _unrecognized = _analyze(snapshot)
    story = stories.get(slug)
    if story is None:
        return None
    view = _story_view(story, snapshot)
    chapter = None
    for item in view["chapters"] + view["over_chapters"]:
        if item["number"] == number:
            chapter = item
            break
    if chapter is None:
        return None
    chosen = None
    if file_id:
        for brief in chapter["versions"]:
            if brief and brief["file_id"] == file_id:
                chosen = story.files_by_id.get(file_id)
                break
        if chosen is None:
            return None
    elif chapter["final_file"]:
        chosen = story.files_by_id.get(chapter["final_file"]["file_id"])
    elif chapter["current_file"]:
        chosen = story.files_by_id.get(
            chapter["current_file"]["file_id"])
    if chosen is None:
        return view, chapter, None, "", None
    text = chosen.get("text")
    if text is None:
        return view, chapter, chosen, None, None
    story_text, brief_text = split_brief(text)
    return view, chapter, chosen, story_text, brief_text


def locked_file_ids(snapshot):
    """Tap file_id bi khoa xoa FINAL (F-09): moi file_id tung vao
    so hop le + file ten FINAL cua truyen da qua cong C."""
    stories, _unrecognized = _analyze(snapshot, include_deleted=True)
    locked = set()
    for story in stories.values():
        _ledger, _broken, ids = _ledger_state(story)
        locked.update(ids)
        _gates, passed, _warnings = _gate_states(story)
        if passed.get("C"):
            final_re = _final_file_re(story.slug)
            gian_re = _gian_khung_final_re(story.slug)
            for item in story.files:
                name = item.get("file_name") or ""
                if final_re.match(name) or gian_re.match(name):
                    locked.add(item.get("file_id"))
    return locked


def protected_sets(snapshot):
    """(task_ids, file_ids, story_count, candidate_count) duoc bao
    ve khoi luu tru/don kho/dat lai (F-11, muc 3.7)."""
    stories, _unrecognized = _analyze(snapshot, include_deleted=True)
    task_ids = set()
    file_ids = set()
    for story in stories.values():
        task_ids.update(story.tree_task_ids)
        for item in story.files:
            file_ids.add(item.get("file_id"))
    candidate_count = 0
    for task in snapshot.get("tasks") or []:
        if BROAD_TASK_RE.match(task.get("title") or "") \
                and task.get("task_id") not in task_ids:
            task_ids.add(task.get("task_id"))
            candidate_count += 1
    for item in snapshot.get("files") or []:
        if _any_story_file_name(item.get("file_name")) \
                and item.get("file_id") not in file_ids:
            file_ids.add(item.get("file_id"))
            candidate_count += 1
    return task_ids, file_ids, len(stories), candidate_count


def count_waiting_gates(snapshot):
    stories, _unrecognized = _analyze(snapshot)
    deleted = snapshot.get("deleted_stories") or {}
    count = 0
    for slug, story in stories.items():
        if slug in deleted:
            continue
        gates, _passed, _warnings = _gate_states(story)
        for code in GATE_ORDER:
            if gates[code]["state"] == "cho-chu-nhan":
                count += 1
    return count

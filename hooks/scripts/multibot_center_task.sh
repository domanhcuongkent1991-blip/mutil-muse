#!/usr/bin/env bash
set -euo pipefail
source "$HATCH_HOOK_RUNTIME"

# Lan viec trung tam rieng (02/12/2026): tach wake center_task
# khoi lan multibot-incoming. Lan cu bi tac nghon FIFO boi hang
# nghin luot wake chat cu thoi vong lap (29-30/11) nen luot viec
# moi xep sau hang ton va khong duoc chay. Hook rieng = lane rieng
# (event-hook:multibot-center-task) khong mang hang ton cu.
# Khoa lap ke hoach duy nhat nam trong center_plan_cycle.
ROOT="$HOME/workspace/multibot-runtime"
CODE="$HOME/workspace/multibot-code"

if [ "${HATCH_HOOK_DRY_RUN:-0}" = "1" ]; then
  silent "dry-run" '{}'
  exit 0
fi

python3 "$CODE/muse-side/center_fetcher.py" --root "$ROOT" || true
center_plan=$(python3 "$ROOT/ops/center_plan_cycle.py" --root "$ROOT" --no-chats 2>/dev/null) || center_plan='{"center_tasks":[],"center_chats":[]}'
python3 "$CODE/muse-side/center_outbox.py" --root "$ROOT" --flush >/dev/null 2>&1 || true

center_task=$(printf '%s' "$center_plan" | python3 -c "import json,sys; d=json.load(sys.stdin); ts=d.get('center_tasks') or []; print(json.dumps(ts[0]) if ts else '')" 2>/dev/null || printf '')

if [ -n "$center_task" ]; then
  payload=$(printf '%s' "$center_task" | python3 -c "import json,sys; d=json.load(sys.stdin); print(json.dumps({'kind':'center_task','account_id':d['account_id'],'center_task_id':d['task_id'],'wake_id':d.get('wake_id'),'ack_task_id':d.get('ack_task_id') or d['task_id']}))")
  # D17: giai phong claim viec cua cac plan viec khong duoc wake
  # trong chu ky (giu lai muc vua wake).
  printf '%s' "$center_plan" | python3 -c '
import json, os, subprocess, sys
woken_raw = sys.argv[1]
code_dir, root = sys.argv[2], sys.argv[3]
woken = json.loads(woken_raw) if woken_raw else None
plan = json.load(sys.stdin)
for task in plan.get("center_tasks") or []:
    account_id = task.get("account_id")
    task_id = task.get("task_id")
    holder = task.get("holder")
    if not account_id or not task_id or not holder:
        continue
    if woken and account_id == woken.get("account_id") \
            and task_id == woken.get("task_id"):
        continue
    try:
        subprocess.run(
            [sys.executable,
             os.path.join(code_dir, "muse-side", "center_claims.py"),
             "release-task", "--root", root,
             "--account-id", account_id, "--task-id", task_id,
             "--holder", holder],
            check=False)
    except OSError as exc:
        print("release_unwoken_center_tasks: %s" % exc, file=sys.stderr)
' "$center_task" "$CODE" "$ROOT" || true
  printf '%s' "$payload" | python3 -c "import json,subprocess,sys; d=json.load(sys.stdin); subprocess.run(['python3','$CODE/muse-side/center_claims.py','mark-wake-emitted','--root','$ROOT','--account-id',d['account_id'],'--task-id',d.get('ack_task_id') or '','--wake-id',d.get('wake_id') or ''],check=False)" >/dev/null 2>&1 || true
  wake "multibot-center-task" "$payload"
else
  silent "no center task" '{}'
fi

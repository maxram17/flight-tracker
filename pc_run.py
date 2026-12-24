# pc_run.py - what Windows Task Scheduler runs on Max's PC every 6 hours (waking it from sleep).
# 1) get the latest saved files from GitHub  2) run one v2 price check (v2/run.py)
# 3) save v2/data/state.json + history.csv back to GitHub, so the cloud watchdog can see the PC ran.
# v2/run.py sends exactly one Telegram per run (including on problems), so this file sends none,
# except a last-resort message if the v2 code can't even be loaded.
import os, shutil, subprocess, sys, time, traceback
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
V2 = os.path.join(HERE, "v2")
os.chdir(HERE)
LOG = os.path.join(HERE, "pc_run.log")
GIT = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
SAVE = ["v2/data/state.json", "v2/data/history.csv"]

try:                                    # keep the log small
    if os.path.getsize(LOG) > 2_000_000:
        lines = open(LOG, encoding="utf-8", errors="replace").readlines()[-5000:]
        open(LOG, "w", encoding="utf-8").writelines(lines)
except OSError:
    pass
try:
    log = open(LOG, "a", encoding="utf-8", errors="replace", buffering=1)
except OSError:
    log = open(os.devnull, "w")
sys.stdout = sys.stderr = log
print(f"\n\n######## PC run {datetime.now():%Y-%m-%d %I:%M %p} ########")


def git(*args):
    try:
        r = subprocess.run([GIT, *args], capture_output=True, text=True, timeout=180,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        print(f"git {' '.join(args)} -> {type(e).__name__}")
        return False
    print(f"git {' '.join(args)} -> {r.returncode} {(r.stdout + r.stderr).strip()[:300]}")
    return r.returncode == 0


def last_resort_alert(msg):
    try:
        import json, urllib.request
        token, chat = open(os.path.join(HERE, "telegram.txt"), encoding="utf-8-sig").read().split()[:2]
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                                     data=json.dumps({"chat_id": chat, "text": msg}).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=30)
    except Exception as e:
        print(f"   Telegram FAILED ({type(e).__name__})")


def stay_awake():
    # Re-asked every 30 s: the request is lost if the PC sleeps anyway and wakes up (Dec 21).
    import ctypes, threading
    def loop():
        while True:
            try:
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
            except Exception:
                pass
            time.sleep(30)
    threading.Thread(target=loop, daemon=True).start()


stay_awake()
# undo a half-finished git step left by a run that was stopped
if any(os.path.isdir(os.path.join(HERE, ".git", d)) for d in ("rebase-merge", "rebase-apply")):
    git("rebase", "--abort")
lock = os.path.join(HERE, ".git", "index.lock")
if os.path.exists(lock) and time.time() - os.path.getmtime(lock) > 600:
    os.remove(lock)
git("pull", "--rebase", "--autostash", "origin", "main")

os.environ.setdefault("FF_PAUSE", "3")
sys.path.insert(0, V2)
code = 0
try:
    import run as v2run
    code = v2run.cli([]) or 0
except SystemExit as e:
    code = e.code or 0
except Exception:
    traceback.print_exc()
    code = 1
    last_resort_alert("Flight tracker problem: the PC check couldn't start. Tell Claude (log: pc_run.log in the flights folder).")
sys.stdout = sys.stderr = log          # v2 may have pointed output at its own log

git("add", "-f", *[f for f in SAVE if os.path.exists(f)])
if git("commit", "-m", f"PC prices {datetime.now():%Y-%m-%d %H:%M}"):
    for attempt in range(3):
        if git("pull", "--rebase", "--autostash", "origin", "main") and git("push", "origin", "main"):
            break
        time.sleep(20)
    else:
        # No extra Telegram here (one message per run): if saves keep failing, the cloud watchdog
        # alerts after 7 hours because it can't see a recent run.
        print("Could not save to GitHub.")
print(f"######## done, exit {code} ########")
sys.exit(code)

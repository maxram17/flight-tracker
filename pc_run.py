# pc_run.py - what Windows Task Scheduler runs on Max's PC (every 6 hours, waking it from sleep).
# 1) get the latest saved prices from GitHub  2) run one price check  3) save results back to GitHub
# Everything is logged to pc_run.log (newest at the bottom). Runs with no window (pythonw.exe).
import os, shutil, subprocess, sys, time, traceback
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
LOG = os.path.join(HERE, "pc_run.log")
GIT = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
FILES = ["prices.csv", "combos.csv", "stays.csv", "tracker_state.json"]

# trim the log so it never grows big
try:
    if os.path.getsize(LOG) > 2_000_000:
        lines = open(LOG, encoding="utf-8", errors="replace").readlines()[-5000:]
        open(LOG, "w", encoding="utf-8").writelines(lines)
except OSError:
    pass
log = open(LOG, "a", encoding="utf-8", errors="replace", buffering=1)
sys.stdout = sys.stderr = log
print(f"\n\n######## PC run {datetime.now():%Y-%m-%d %I:%M %p} ########")


def git(*args):
    r = subprocess.run([GIT, *args], capture_output=True, text=True, timeout=180,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    print(f"git {' '.join(args)} -> {r.returncode} {(r.stdout + r.stderr).strip()[:500]}")
    return r.returncode == 0


def notify(msg):
    # Telegram alert even if combo.py itself can't load
    try:
        import combo
        combo.send(msg)
        return
    except Exception:
        pass
    try:
        import json, urllib.request
        token, chat = open(os.path.join(HERE, "telegram.txt"), encoding="utf-8-sig").read().split()[:2]
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                                     data=json.dumps({"chat_id": chat, "text": msg}).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=30)
        print("   Telegram sent.")
    except Exception as e:
        print(f"   Telegram FAILED ({type(e).__name__})")


def stay_awake():
    # Keep Windows from sleeping in the middle of a run. Re-asked every 30 s, because the request
    # is lost if the PC sleeps anyway (e.g. someone presses Sleep) and wakes up again (Dec 21).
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
# If the last run was stopped in the middle of saving to GitHub (Task Scheduler now stops a stuck run
# when the next one is due), undo its half-finished git step so this run can save normally.
if os.path.isdir(os.path.join(HERE, ".git", "rebase-merge")) or os.path.isdir(os.path.join(HERE, ".git", "rebase-apply")):
    git("rebase", "--abort")
lock = os.path.join(HERE, ".git", "index.lock")
if os.path.exists(lock) and time.time() - os.path.getmtime(lock) > 600:
    os.remove(lock)
    print("removed stale .git/index.lock")
git("pull", "--rebase", "--autostash", "origin", "main")

os.environ.setdefault("FF_PAUSE", "3")      # home internet: Google is fine with a short pause
sys.argv = ["combo.py", "--once"]
code = 0
try:
    import combo
    combo.main()
except SystemExit as e:
    code = e.code or 0
except Exception:              # combo.py couldn't even start (its own errors alert from inside)
    traceback.print_exc()
    code = 1
    notify("Flight tracker problem: the PC check couldn't start. Tell Claude (log: pc_run.log in the flights folder).")

git("add", *[f for f in FILES if os.path.exists(f)])
if git("commit", "-m", f"PC prices {datetime.now():%Y-%m-%d %H:%M}"):
    for attempt in range(3):
        if git("pull", "--rebase", "--autostash", "origin", "main") and git("push", "origin", "main"):
            break
        time.sleep(20)
    else:
        notify("Flight tracker problem: the PC check ran but couldn't save to GitHub, so the cloud "
               "watchdog will think it didn't run. Tell Claude (log: pc_run.log).")
print(f"######## done, exit {code} ########")
sys.exit(code)

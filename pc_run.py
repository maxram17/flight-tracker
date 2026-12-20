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


git("pull", "--rebase", "--autostash", "origin", "main")

os.environ.setdefault("FF_PAUSE", "3")      # home internet: Google is fine with a short pause
sys.argv = ["combo.py", "--once"]
code = 0
try:
    import combo
    combo.main()
except SystemExit as e:
    code = e.code or 0
except Exception:
    traceback.print_exc()
    code = 1

git("add", *[f for f in FILES if os.path.exists(f)])
if git("commit", "-m", f"PC prices {datetime.now():%Y-%m-%d %H:%M}"):
    for attempt in range(3):
        if git("pull", "--rebase", "--autostash", "origin", "main") and git("push", "origin", "main"):
            break
        time.sleep(20)
print(f"######## done, exit {code} ########")
sys.exit(code)

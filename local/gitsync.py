"""Commit and push a few data files from Mary's Mac. Pulls first so it never fights the cloud runs' commits."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def commit_push(paths, message):
    rel = [str(Path(p).resolve().relative_to(ROOT)) for p in paths]
    git("add", *rel)
    if git("diff", "--cached", "--quiet").returncode == 0:
        print("git: nothing new"); return True
    c = git("commit", "-m", message)
    if c.returncode: print("git commit failed:", c.stderr.strip()); return False
    for _ in range(2):  # a cloud run may have pushed in between: rebase onto it and retry once
        if git("pull", "--rebase", "--autostash", "-q").returncode: break
        p = git("push", "-q")
        if p.returncode == 0: print("git: pushed"); return True
    print("git push failed; will retry next time"); return False


def pull():
    r = git("pull", "--rebase", "--autostash", "-q")
    return r.returncode == 0

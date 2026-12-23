#!/usr/bin/env python3
"""One scheduled run. Updates rates + forecast, commits changes to data/*.json."""
import json, os, subprocess, sys, time
from datetime import datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

def run(script):
    return subprocess.run([sys.executable, script], cwd=ROOT).returncode

def git(*a):
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)

def commit():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    git("config", "user.name", "pj-rates-bot")
    git("config", "user.email", "actions@users.noreply.github.com")
    git("add", "data")
    if git("diff", "--staged", "--quiet").returncode == 0:
        print("No changes to commit in data/")
        return
    git("commit", "-m", "Update rates " + datetime.now(IST).strftime("%Y-%m-%d %H:%M IST"))
    for attempt in range(5):
        git("pull", "--rebase", "origin", "main")
        push_res = git("push", "origin", "main")
        if push_res.returncode == 0:
            print("Successfully pushed update")
            return
        print(f"Push attempt {attempt + 1} failed: {push_res.stderr.strip()}")
        time.sleep(5)
    print("::error::git push failed. Check Settings > Actions > General > Workflow permissions = Read and write.")

def step():
    rc = run("scripts/update_rates.py")
    run("scripts/forecast.py")
    commit()
    return rc

def has_today_rate():
    try:
        path = os.path.join(ROOT, "data", "rates.json")
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        now = datetime.now(IST)
        today = now.strftime("%Y-%m-%d")
        if not d.get("g22") or d["g22"][-1][0] < today:
            return False
        if d.get("revisions", {}).get(today):
            return True
        upd = d.get("updated", "")
        if upd.startswith(today):
            dt = datetime.fromisoformat(upd).astimezone(IST)
            return (dt.hour, dt.minute) >= (9, 15)
        return False
    except Exception:
        return False

def rates_sig():
    try:
        with open(os.path.join(ROOT, "data", "rates.json"), "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        return ""

def is_release_window(t):
    mins = t.hour * 60 + t.minute
    # Exact IST market update windows: 9:25-9:45, 14:25-14:40, 16:25-16:40, 17:25-17:40
    return any(lo <= mins <= hi for lo, hi in ((565, 585), (865, 880), (985, 1000), (1045, 1060)))

def run_morning_watchdog():
    rc = 1
    while True:
        t = datetime.now(IST)
        if t.hour > 11 or (t.hour == 11 and t.minute >= 35):
            return 0 if rc == 0 else 1
        # Wait until 9:15 AM IST before polling aggressively for morning release
        if t.hour < 9 or (t.hour == 9 and t.minute < 15):
            secs = max(15, (9 * 60 + 15 - (t.hour * 60 + t.minute)) * 60 - t.second)
            time.sleep(min(secs, 300))
            continue
        rc = step()
        if has_today_rate():
            print("Today's morning rate acquired and pushed.")
            return 0
        time.sleep(45)

def run_intraday_watchdog():
    rc = 0
    while True:
        t = datetime.now(IST)
        if t.hour > 18 or (t.hour == 18 and t.minute >= 5):
            return 0 if rc == 0 else 1
        rc = step()
        t = datetime.now(IST)
        mins = t.hour * 60 + t.minute
        # Poll every 60s around exact revision windows (14:20-14:45, 16:20-16:45, 17:20-17:45), 120s otherwise
        hot = any(lo <= mins <= hi for lo, hi in ((860, 885), (980, 1005), (1040, 1065)))
        time.sleep(60 if hot else 120)

def main():
    t = datetime.now(IST)
    ev = os.environ.get("GITHUB_EVENT_NAME", "")
    # Scheduled watchdogs run continuously across the morning and afternoon/evening IST market windows
    if ev == "schedule":
        if (8 <= t.hour < 10 or (t.hour == 10 and t.minute < 30)) or (10 <= t.hour < 12 and not has_today_rate()):
            return run_morning_watchdog()
        if 13 <= t.hour < 18:
            return run_intraday_watchdog()
    # Immediate webhook / manual trigger: check now, and retry once in 60s if right on a release window with no change yet
    if 9 <= t.hour < 11 and not has_today_rate():
        rc = 1
        for i in range(3):
            rc = step()
            if has_today_rate():
                print(f"Today's rate acquired on attempt {i + 1}")
                return 0
            if i < 2:
                time.sleep(60)
        return 1 if rc != 0 else 0
    elif is_release_window(t):
        before = rates_sig()
        rc = step()
        if rates_sig() == before:
            time.sleep(60)
            rc = step()
        return 1 if rc != 0 else 0
    else:
        rc = step()
        return 1 if rc != 0 else 0

if __name__ == "__main__":
    sys.exit(main())

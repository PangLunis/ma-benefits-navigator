"""Scheduled refresh for the Medicare plan data (Ryan, 2026-09-26: "rebuild each quarter with a safety check").

Runs daily; does real work only when CMS has posted a new file (new landscape stamp or new SPUF quarterly file).
For each year that has data (this year and, once CMS posts it, next year):
  1. build.py      - download + rebuild data/medicare/<year>/ (refuses to write if its own checks fail)
  2. calibrate.py  - package sizes for any new non-pill drug (Plan Finder, slow and polite)
  3. build.py      - rebuild with the new package sizes
  4. parity.py     - the page's engine must equal the reference math to the cent (and a broken copy must not)
  5. verify.py     - the page's numbers must match Medicare Plan Finder (PASS / FAIL / COULD NOT MEASURE)
Only if 4 and 5 PASS is the new data committed. It is pushed to the live site only when PUBLISH is on
(off until the Oct 15, 2026 launch); otherwise it goes to the medicare-2027 branch and Ryan gets a text.
Any FAIL or COULD NOT MEASURE: nothing is committed, the previous data stays, and Ryan gets a text saying which.
"""
import datetime, json, os, subprocess, sys, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PY = sys.executable
PW_PY = os.environ.get("BF_PLAYWRIGHT_PY", sys.executable)        # a Python that has Playwright installed
NOTIFY = os.environ.get("BF_NOTIFY_CMD", "")                      # command that texts the owner; message on stdin
PUBLISH = os.path.exists(os.path.join(ROOT, "tools", "medicare", "PUBLISH"))   # touch this file at launch
BRANCH = "main" if PUBLISH else "medicare-2027"
STATE = os.path.join(ROOT, ".cache", "medicare", "refresh_state.json")
RUNLOG = os.path.join(ROOT, ".cache", "medicare", "refresh.log")
LOG = []


def say(msg):
    LOG.append(msg); print(msg, flush=True)


def text_ryan(msg, state=None):
    """True if it went out. If not, the message waits in the state file and goes first on the next run."""
    if not NOTIFY:
        say("(no BF_NOTIFY_CMD set - message not sent)"); return False
    try:
        r = subprocess.run(NOTIFY, shell=True, input=msg, text=True, timeout=60, capture_output=True)
        if r.returncode == 0: return True
        say(f"(could not send text: exit {r.returncode} {(r.stderr or r.stdout).strip()[-200:]})")
    except Exception as e:
        say(f"(could not send text: {e})")
    if state is not None: state["unsent"] = (state.get("unsent") or []) + [msg]
    return False


def send_waiting(state):
    for msg in state.pop("unsent", None) or []: text_ryan("(from an earlier run, couldn't be sent then) " + msg, state)


def git(*args):
    """(ok, last line of what it said)"""
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    out = (r.stdout + r.stderr).strip().splitlines()
    return r.returncode == 0, (out[-1] if out else f"exit {r.returncode}")


def publish(msg, branch):
    """Commit data/medicare and push it. (what happened, problem or "")"""
    ok, why = git("add", "data/medicare")
    if not ok: return "", f"git add failed: {why}"
    if git("diff", "--cached", "--quiet")[0]:
        say("verified; data identical to what is committed - nothing to commit")
    else:
        ok, why = git("commit", "-qm", msg)
        if not ok: return "", f"the commit failed: {why}"
    ok, why = git("push", "-q", "origin", branch)
    if not ok: return "committed on Pang", f"the push to GitHub failed: {why}"
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    there = subprocess.run(["git", "ls-remote", "origin", f"refs/heads/{branch}"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    if not head or not there or there[0] != head: return "committed on Pang", f"GitHub's {branch} isn't on the new commit"
    return "pushed", ""


def run(cmd, py=PY):
    say("$ " + " ".join(cmd))
    r = subprocess.run([py] + cmd, cwd=ROOT, capture_output=True, text=True)
    tail = (r.stdout + r.stderr).strip().splitlines()[-6:]
    for t in tail: say("   " + t)
    return r.returncode


def sources_changed(year):
    """(True/False, sources) | ("NOT POSTED", why) | ("CANNOT TELL", why)"""
    ix = os.path.join(ROOT, "data", "medicare", "index.json")
    old = (json.load(open(ix))["years"].get(str(year), {}) if os.path.exists(ix) else {}).get("sources", {})
    sys.path.insert(0, os.path.join(ROOT, "tools", "medicare"))
    import build
    try:
        lurl, _ = build.landscape_url(year); surl = build.spuf_url(year)
    except build.CannotTell as e:
        return "CANNOT TELL", str(e)
    except build.NotPosted as e:
        if old:                                  # we built this year from those files once, so they were posted
            return "CANNOT TELL", f"{e} - but this year's data was built from it before"
        return "NOT POSTED", str(e)
    new = {"landscape": lurl, "spuf": surl}
    return (new["landscape"] != old.get("landscape") or new["spuf"] != old.get("spuf")), new


def years_to_check(today):
    """This year's plans stop mattering once open enrollment closes (Dec 7); after that only next year's do."""
    return [today.year + 1] if (today.month, today.day) > (12, 7) else [today.year, today.year + 1]


def blind_days(state, blind, today):
    """How many days in a row the CMS lists couldn't be read; says whether to text Ryan (day 3, then weekly)."""
    if not blind:
        state.pop("blind_since", None); state.pop("blind_told", None)
        return 0, False
    since = datetime.date.fromisoformat(state.setdefault("blind_since", today.isoformat()))
    n = (today - since).days + 1
    told = state.get("blind_told")
    tell = n >= 3 and (not told or (today - datetime.date.fromisoformat(told)).days >= 7)
    if tell: state["blind_told"] = today.isoformat()
    return n, tell


def overdue(state, year, today):
    """This year's plans are already on sale but CMS's file still isn't listed after Jan 20 (it came Jan 7-14 in past
    years): either it's late or it moved and we're looking in the wrong place. Text once, then weekly."""
    if year != today.year or (today.month, today.day) < (1, 20): return False
    told = state.get("late_told")
    if told and (today - datetime.date.fromisoformat(told)).days < 7: return False
    state["late_told"] = today.isoformat()
    return True


def save(state, today, result):
    state.update(last_run=datetime.datetime.now().isoformat(timespec="seconds"), result=result)
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".new"
    json.dump(state, open(tmp, "w"), indent=1); os.replace(tmp, STATE)
    with open(RUNLOG, "a") as f:                 # /tmp is emptied at every restart, so the history lives here
        f.write(f"== {state['last_run']} {result}\n" + "\n".join(LOG) + "\n")


def main():
    """Whatever goes wrong, it is written down and Ryan hears about it: a crash used to leave only a file in /tmp."""
    today = datetime.date.today()
    try: state = json.load(open(STATE))
    except (OSError, ValueError): state = {}
    send_waiting(state)
    try:
        return check(state, today)
    except Exception as e:
        import traceback
        say(traceback.format_exc())
        if state.get("crash_told") != type(e).__name__ + today.strftime("%G-%V"):      # once a week per kind
            state["crash_told"] = type(e).__name__ + today.strftime("%G-%V")
            text_ryan(f"Medicare data refresh stopped with an error, so today's check didn't happen: {type(e).__name__}: {str(e)[:200]}", state)
        save(state, today, "CRASHED"); return 4


def check(state, today):
    years = years_to_check(today)
    changed_years, blind = [], []
    force = os.environ.get("BF_FORCE_YEAR")              # test hook: treat this year as changed (runs the full pipeline)
    for y in years:
        ch, info = sources_changed(y)
        if force and str(y) == force and ch in (True, False): ch = True
        if ch == "NOT POSTED": 
            say(f"{y}: not posted yet ({info})")
            if overdue(state, y, today):
                text_ryan(f"Medicare data refresh: {y} plans are already in effect but CMS still doesn't list the file ({info}). "
                          "It may be late, or it may have moved. The data we have stays as it is.", state)
            continue
        if ch == "CANNOT TELL": say(f"{y}: COULD NOT MEASURE ({info})"); blind.append(f"{y}: {info}"); continue
        if ch: changed_years.append(y); say(f"{y}: new CMS files -> {info}")
        else: say(f"{y}: unchanged")
    n, tell = blind_days(state, blind, today)
    if tell:
        text_ryan(f"Medicare data refresh: could not read Medicare's file lists, {n} days in a row. "
                  "The data we have stays as it is.\n" + "\n".join("- " + b for b in blind), state)
    if not changed_years:
        say("nothing to do" if not blind else "could not check")
        save(state, today, "COULD NOT MEASURE" if blind else "NOTHING NEW"); return 3 if blind else 0
    cur = subprocess.run(["git", "branch", "--show-current"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if cur != BRANCH:   # runs in its own git worktree that stays on BRANCH; never switch branches under someone's edits
        text_ryan(f"Medicare data refresh skipped: its worktree is on '{cur}', expected '{BRANCH}'.", state)
        save(state, today, "SKIPPED (wrong branch)"); return 2
    results = {}
    for y in changed_years:
        st = "PASS"
        if run(["tools/medicare/build.py", "--year", str(y)]): st = "FAIL (build checks)"
        elif run(["tools/medicare/calibrate.py", "--year", str(y)], py=PW_PY): st = "COULD NOT MEASURE (calibration)"
        elif run(["tools/medicare/build.py", "--year", str(y)]): st = "FAIL (rebuild)"
        elif run(["tools/medicare/parity.py", str(y)]): st = "FAIL (engine parity)"
        else:
            rc = run(["tools/medicare/verify.py", "--year", str(y)], py=PW_PY)
            st = {0: "PASS", 1: "FAIL (does not match Medicare Plan Finder)", 2: "COULD NOT MEASURE (Plan Finder)"}.get(rc, f"FAIL (rc {rc})")
        results[y] = st
    ok = [y for y, s in results.items() if s == "PASS"]
    bad = {y: s for y, s in results.items() if s != "PASS"}
    if bad:
        subprocess.run(["git", "checkout", "-q", "--", "data/medicare"], cwd=ROOT)     # keep the previous, verified data
        subprocess.run(["git", "clean", "-fdq", "data/medicare"], cwd=ROOT)
    done, problem = "", ""
    if ok and not bad:
        done, problem = publish(f"Medicare data refresh {', '.join(map(str, ok))} (verified vs Plan Finder)", BRANCH)
        if problem: say(problem)
    lines = [f"Medicare data refresh ({today}):"] + [f"- {y}: {s}" for y, s in results.items()]
    if bad: lines.append("Nothing was published; the site keeps the last verified data.")
    elif problem: lines.append(f"The data passed its checks but is NOT {'live' if PUBLISH else 'saved to GitHub'}: {problem}.")
    elif not PUBLISH: lines.append(f"Saved to the {BRANCH} branch (not live until launch).")
    else: lines.append("Live on benefighter.com.")
    if 2027 in ok and not bad and not problem and not PUBLISH: lines.append("2027 plan data is in and matches Medicare's Plan Finder — ready to launch when you say.")
    text_ryan("\n".join(lines), state)
    save(state, today, "FAIL" if bad else "NOT SAVED" if problem else "PASS")
    return 1 if bad or problem else 0


if __name__ == "__main__":
    sys.exit(main())

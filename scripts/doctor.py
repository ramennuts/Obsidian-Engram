#!/usr/bin/env python3
"""Engram doctor — check that your setup is wired correctly.

Run anytime: `python3 scripts/doctor.py`. It verifies the vault, the memory-spine
files, the hook registration, and the skill install, then prints a tidy report with
fixes for anything missing. Read-only; changes nothing.
"""
import json
import os
import sys

VAULT = os.environ.get("ENGRAM_VAULT", os.path.expanduser("~/vault"))
MEMORY = os.environ.get("ENGRAM_MEMORY", "")
SETTINGS = os.path.expanduser("~/.claude/settings.json")
SKILL = os.path.expanduser("~/.claude/skills/handoff/SKILL.md")
REFLECT = os.path.expanduser("~/.claude/skills/reflect/SKILL.md")

OK, WARN, BAD = "✅", "⚠️ ", "❌"


def tilde(p):
    return p.replace(os.path.expanduser("~"), "~")


def check(label, ok, detail="", fix=""):
    mark = OK if ok is True else (WARN if ok == "warn" else BAD)
    if detail and "/" in detail:
        detail = tilde(detail)
    line = f"{mark} {label}"
    if detail:
        line += f" — {detail}"
    print(line)
    if ok is not True and fix:
        print(f"     ↳ fix: {fix}")
    return ok is True


def recall_health(vault=None, now=None):
    """[(label, ok, detail, fix)] for `recall`: is it being used, and is the
    optional meaning search installed and caught up? The meaning-search
    sidecar fails OPEN (keyword-only), so this line is its named backstop."""
    import sqlite3
    import time
    vault = vault or VAULT
    now = now or time.time()
    rdir = os.path.join(vault, ".recall")
    idx, vdb = os.path.join(rdir, "index.db"), os.path.join(rdir, "vectors.db")
    out = []
    if not os.path.isfile(idx):
        return [("recall index", "warn", "never built",
                 "run `python3 scripts/recall.py --rebuild` once")]
    days = (now - os.path.getmtime(idx)) / 86400
    usage = os.path.join(vault, "machine", "metrics", "recall-usage.jsonl")
    # Usage comes from the search log, NOT the index's mtime: any rebuild
    # refreshes the index, which made three unused weeks look healthy.
    recent, logged = 0, os.path.isfile(usage)
    if logged:
        cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now - 7 * 86400))
        with open(usage, encoding="utf-8") as f:
            for line in f:
                try:
                    recent += json.loads(line).get("ts", "") >= cutoff
                except ValueError:
                    continue
    healthy = recent > 0 if logged else days <= 7
    out.append(("recall in use", True if healthy else "warn",
                f"{recent} search(es) in the last 7 days" if logged
                else f"no usage log yet; index last refreshed {days:.0f} day(s) ago",
                "nothing is searching past work: sessions should run recall before "
                "re-deriving it (the bootstrap teaches this)"))
    embed_py = os.environ.get("ENGRAM_EMBED_PY",
                              os.path.expanduser("~/.cache/engram-embed/venv/bin/python"))
    if not os.path.isfile(vdb):
        out.append(("recall meaning search (optional)", "warn", "not installed; keyword only",
                    "scripts/install_recall_vectors.sh, then recall.py --rebuild-vectors"))
        return out
    if not os.path.exists(embed_py):
        out.append(("recall meaning search", "warn",
                    "vectors.db exists but the sidecar venv is gone (keyword only)",
                    "re-run scripts/install_recall_vectors.sh"))
        return out
    try:
        c, d = sqlite3.connect(vdb, timeout=2), sqlite3.connect(idx, timeout=2)
        fresh = dict(d.execute("SELECT path, mtime FROM docs"))
        have = dict(c.execute("SELECT path, MAX(mtime) FROM chunks GROUP BY path"))
        c.close()
        d.close()
    except sqlite3.Error as e:
        return out + [("recall meaning search", "warn", f"unreadable ({e})", "")]
    behind = sum(1 for p, m in fresh.items() if have.get(p) != m)
    out.append(("recall meaning search", True if behind <= 25 else "warn",
                f"{len(fresh) - behind}/{len(fresh)} docs embedded",
                "run any recall search (it catches up 15 s at a time) or "
                "`python3 scripts/recall.py --rebuild-vectors`"))
    return out


def suggest_health(vault=None, now=None, settings=None):
    """[(label, ok, detail, fix)] for the recall-suggest UserPromptSubmit hook.

    An alarm ships with its reader: recall-suggest.jsonl would otherwise be a
    metric nothing looks at. This reports whether the nudge is WIRED, how often
    it fired, and — the number that decides if the nudge earns its context — how
    many fires were followed by an actual search inside CONVERT_WINDOW.
    """
    import time
    vault = vault or VAULT
    now = now or time.time()
    settings = settings or SETTINGS
    CONVERT_WINDOW = 15 * 60          # a nudge honoured later than this is noise
    out = []

    wired = False
    if os.path.isfile(settings):
        try:
            with open(settings, encoding="utf-8") as f:
                data = json.load(f)
            wired = any("recall-suggest.py" in c.get("command", "")
                        for grp in data.get("hooks", {}).get("UserPromptSubmit", [])
                        for c in grp.get("hooks", []))
        except (json.JSONDecodeError, OSError):
            wired = False
    if not wired:
        return [("recall nudge hook", "warn", "built but NOT registered",
                 "add hooks/recall-suggest.py as a UserPromptSubmit hook "
                 "(see docs/recall-suggest.md)")]

    # The nudge's client/personal suppression is only active when a pin dir is
    # configured. An unset var would otherwise be a SILENT loss of suppression,
    # so it is reported rather than assumed.
    if not os.environ.get("ENGRAM_PIN_DIR"):
        out.append(("recall nudge domain suppression", "warn",
                    "inactive — ENGRAM_PIN_DIR is unset, so the nudge can fire "
                    "in a client/personal session",
                    "set ENGRAM_PIN_DIR to the session-pin directory in the "
                    "settings env block (see docs/RECALL-SUGGEST.md)"))

    slog = os.path.join(vault, "machine", "metrics", "recall-suggest.jsonl")
    ulog = os.path.join(vault, "machine", "metrics", "recall-usage.jsonl")
    if not os.path.isfile(slog):
        return out + [("recall nudge hook", "warn",
                       "registered, no fires logged yet",
                       "none needed yet; re-check after a few sessions")]

    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now - 7 * 86400))

    def _stamps(path, keep=lambda r: True):
        rows = []
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    ts = r.get("ts", "")
                    if ts >= cutoff and keep(r):
                        rows.append(ts)
        except OSError:
            return []
        return sorted(rows)

    fires = _stamps(slog, lambda r: r.get("fired"))
    suppressed = _stamps(slog, lambda r: not r.get("fired"))
    searches = _stamps(ulog)

    def _epoch(ts):
        try:
            return time.mktime(time.strptime(ts, "%Y-%m-%dT%H:%M:%S"))
        except ValueError:
            return None

    se = [e for e in (_epoch(t) for t in searches) if e is not None]
    converted = 0
    for f_ts in fires:
        fe = _epoch(f_ts)
        if fe is None:
            continue
        converted += any(fe <= e <= fe + CONVERT_WINDOW for e in se)

    if not fires:
        out.append(("recall nudge fired", "warn",
                    f"0 fires in 7 days ({len(suppressed)} matched-then-suppressed)",
                    "either no retrospective prompts came in, or the matcher is "
                    "too narrow — check the suppression reasons in "
                    "machine/metrics/recall-suggest.jsonl"))
        return out

    rate = converted / len(fires)
    out.append(("recall nudge fired", True,
                f"{len(fires)} time(s) in 7 days "
                f"({len(suppressed)} matched-then-suppressed)", ""))
    out.append(("recall nudge honoured", True if rate >= 0.5 else "warn",
                f"{converted}/{len(fires)} fires led to a search within 15 min",
                "the nudge is being ignored: either it fires on the wrong "
                "prompts or its wording needs to be more direct"))
    return out


def main():
    print(f"Engram doctor — vault: {tilde(VAULT)}\n")
    passed = True

    passed &= check(
        "Vault directory exists", os.path.isdir(VAULT), VAULT,
        f"create it or set ENGRAM_VAULT, e.g. `cp -R vault-template {VAULT}`",
    )

    for fname, role in (("LIVE-STATE.md", "ground-truth board"),
                        ("build-queue.md", "work queue")):
        p = os.path.join(VAULT, fname)
        passed &= check(f"{fname} present ({role})", os.path.isfile(p), "",
                        f"copy it from vault-template/ into {VAULT}")

    hdir = os.path.join(VAULT, "handoffs")
    handoffs = list(os.listdir(hdir)) if os.path.isdir(hdir) else []
    md = [f for f in handoffs if f.endswith(".md")]
    if not os.path.isdir(hdir):
        passed &= check("handoffs/ directory present", False, "",
                        f"mkdir {hdir}")
    else:
        check("handoffs/ has at least one handoff",
              "warn" if not md else True,
              f"{len(md)} handoff(s)" if md else "none yet",
              "write one with the /handoff skill at the end of a session")

    # SessionStart hook registered?
    hook_ok = False
    if os.path.isfile(SETTINGS):
        try:
            with open(SETTINGS, encoding="utf-8") as f:
                data = json.load(f)
            cmds = [
                c.get("command", "")
                for grp in data.get("hooks", {}).get("SessionStart", [])
                for c in grp.get("hooks", [])
            ]
            hook_ok = any("session-start.py" in c for c in cmds)
        except (json.JSONDecodeError, OSError):
            hook_ok = False
    passed &= check(
        "SessionStart hook registered", hook_ok, SETTINGS,
        "merge the hooks block from settings.example.json into ~/.claude/settings.json",
    )

    passed &= check(
        "/handoff skill installed", os.path.isfile(SKILL), SKILL,
        "cp -R skills/handoff ~/.claude/skills/",
    )
    check(
        "/reflect skill installed (optional)",
        True if os.path.isfile(REFLECT) else "warn", REFLECT,
        "cp -R skills/reflect ~/.claude/skills/",
    )

    # Durable-memory layer (optional — only checked if ENGRAM_MEMORY is set).
    if MEMORY:
        idx = os.path.join(MEMORY, "MEMORY.md")
        passed &= check("Durable memory dir exists", os.path.isdir(MEMORY), MEMORY,
                        f"cp -R memory-template {MEMORY}")
        check("MEMORY.md index present",
              True if os.path.isfile(idx) else "warn", "",
              f"add a MEMORY.md index in {MEMORY}")
        print("     (run `python3 scripts/memory_lint.py` to check index integrity)")
    else:
        check("Durable-memory layer", "warn", "ENGRAM_MEMORY not set",
              "optional — set ENGRAM_MEMORY to your memory/ dir to enable Layer-1 checks")

    for label, ok, detail, fix in recall_health():
        check(label, ok, detail, fix)

    for label, ok, detail, fix in suggest_health():
        check(label, ok, detail, fix)       # advisory: never fails the doctor

    print()
    if passed:
        print("All good — start a new session and the bootstrap will auto-inject. 🎉")
        return 0
    print("Some checks need attention (see fixes above).")
    return 1


if __name__ == "__main__":
    sys.exit(main())

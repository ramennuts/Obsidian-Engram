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


def suggest_health(vault=None, now=None, settings=None, env=None):
    """[(label, ok, detail, fix)] for the recall-suggest UserPromptSubmit hook.

    An alarm ships with its reader: recall-suggest.jsonl would otherwise be a
    metric nothing looks at. Board 2026-09-26 found this reader wrong in five
    ways and gated wiring on fixing it, because the whole point of wiring the
    hook is to MEASURE whether a nudge beats a teach-line — and a broken reader
    buys a week of unreadable numbers. Fixed here:
      G2  read the hook's environment (the settings `env` block) rather than the
          doctor's own shell, which produced both false alarms and false
          all-clears; verify the pin dir is a readable DIRECTORY, not merely a
          non-empty string; report which source and the resolved path; and emit
          the suppression line even when registration is unrecognised.
      G4  break the suppressed rows out BY REASON, and surface `no-pin-yet` —
          the turn-0 exposure — as its own number.
      G5  consume each search at most once, and ignore `scoped` searches, which
          come from pinned sessions where the nudge is silent by design.
    """
    import time
    vault = vault or VAULT
    now = now or time.time()
    settings = settings or SETTINGS
    CONVERT_WINDOW = 15 * 60          # a nudge honoured later than this is noise
    out = []

    # --- registration: read settings.json AND settings.local.json (both carry
    # hooks blocks on this machine), and never die on a hand-edited shape.
    wired, env_block = False, {}
    for path in (settings, os.path.join(os.path.dirname(settings),
                                        "settings.local.json")):
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(data, dict):
            continue
        if isinstance(data.get("env"), dict):
            env_block.update(data["env"])
        hooks = data.get("hooks")
        if not isinstance(hooks, dict):
            continue
        for grp in hooks.get("UserPromptSubmit") or []:
            if not isinstance(grp, dict):
                continue
            for c in grp.get("hooks") or []:
                if isinstance(c, dict) and "recall-suggest.py" in str(
                        c.get("command", "")):
                    wired = True

    # --- G2: the pin dir as the HOOK would see it. Settings env first, because
    # that is the environment the hook actually runs in; the doctor's own shell
    # is only a fallback and is reported as such (a GUI-launched app does not
    # inherit a shell profile, so the two diverge in practice).
    env = env if env is not None else os.environ
    pin, source = env_block.get("ENGRAM_PIN_DIR"), "settings env"
    if not pin:
        pin, source = env.get("ENGRAM_PIN_DIR"), "doctor's shell only"
    if not pin:
        out.append(("recall nudge domain suppression", "warn",
                    "INACTIVE — ENGRAM_PIN_DIR is set nowhere, so the nudge can "
                    "fire in a client/personal session",
                    "set ENGRAM_PIN_DIR in the settings env block (see "
                    "docs/RECALL-SUGGEST.md)"))
    else:
        expanded = os.path.expanduser(pin)
        usable = os.path.isdir(expanded) and os.access(expanded, os.R_OK)
        if not usable:
            out.append(("recall nudge domain suppression", "warn",
                        f"pin dir NOT READABLE ({tilde(expanded)}, from "
                        f"{source}) — the hook refuses to nudge while it cannot "
                        f"establish a domain",
                        "fix the path, or unset it if this machine has no "
                        "client/personal domains"))
        elif source != "settings env":
            out.append(("recall nudge domain suppression", "warn",
                        f"only in {source} ({tilde(expanded)}) — the hook may "
                        f"not inherit it",
                        "move ENGRAM_PIN_DIR into the settings env block so the "
                        "hook sees it too"))
        else:
            out.append(("recall nudge domain suppression", True,
                        f"active ({tilde(expanded)}, from {source})", ""))

    if not wired:
        return out + [("recall nudge hook", "warn",
                       "built but NOT registered",
                       "add hooks/recall-suggest.py as a UserPromptSubmit hook "
                       "(see docs/RECALL-SUGGEST.md)")]

    slog = os.path.join(vault, "machine", "metrics", "recall-suggest.jsonl")
    ulog = os.path.join(vault, "machine", "metrics", "recall-usage.jsonl")
    if not os.path.isfile(slog):
        return out + [("recall nudge hook", "warn",
                       "registered, no fires logged yet",
                       "none needed yet; re-check after a few sessions")]

    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now - 7 * 86400))

    def _rows(path):
        rows = []
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(r, dict) and r.get("ts", "") >= cutoff:
                        rows.append(r)
        except OSError:
            return []
        return rows

    srows = _rows(slog)
    fires = sorted(r.get("ts", "") for r in srows if r.get("fired"))
    supp = [r for r in srows if not r.get("fired")]
    # G5: a scoped search came from a pinned session, where the nudge is silent
    # by design, so it can never be a conversion.
    searches = sorted(r.get("ts", "") for r in _rows(ulog) if not r.get("scoped"))

    def _epoch(ts):
        try:
            return time.mktime(time.strptime(ts, "%Y-%m-%dT%H:%M:%S"))
        except ValueError:
            return None

    # G4: the turn-0 exposure, named and sized.
    no_pin = sum(1 for r in srows if r.get("fired")
                 and r.get("reason") == "no-pin-yet")
    if no_pin:
        out.append(("recall nudge turn-0 exposure", "warn",
                    f"{no_pin} of {len(fires)} fire(s) had no session pin yet, so "
                    f"a client/personal session could have been nudged",
                    "expected while the pin is written by a PreToolUse hook; "
                    "if this number is material, gate the nudge on a turn-0 "
                    "domain signal (board VERDICT.md, deferred item)"))

    if not fires:
        by_reason = ", ".join(f"{r}={sum(1 for x in supp if x.get('reason') == r)}"
                              for r in sorted({x.get("reason") for x in supp} - {None}))
        out.append(("recall nudge fired", "warn",
                    f"0 fires in 7 days ({len(supp)} matched-then-suppressed"
                    + (f": {by_reason}" if by_reason else "") + ")",
                    "either no retrospective prompts came in, or the matcher is "
                    "too narrow — the suppression reasons above say which"))
        return out

    # G5: each search is consumed by at most ONE fire, earliest first, so one
    # search can no longer report several nudges as honoured.
    se = sorted(e for e in (_epoch(t) for t in searches) if e is not None)
    used, converted = set(), 0
    for f_ts in fires:
        fe = _epoch(f_ts)
        if fe is None:
            continue
        for i, e in enumerate(se):
            if i in used or e < fe:
                continue
            if e <= fe + CONVERT_WINDOW:
                used.add(i)
                converted += 1
            break

    by_reason = ", ".join(f"{r}={sum(1 for x in supp if x.get('reason') == r)}"
                          for r in sorted({x.get("reason") for x in supp} - {None}))
    out.append(("recall nudge fired", True,
                f"{len(fires)} time(s) in 7 days ({len(supp)} "
                f"matched-then-suppressed"
                + (f": {by_reason}" if by_reason else "") + ")", ""))
    rate = converted / len(fires)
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

    for reader in (recall_health, suggest_health):
        try:
            rows = reader()
        except Exception as e:                  # advisory readers NEVER fail the
            rows = [(reader.__name__, "warn",   # doctor (board follow-up)
                     f"check itself errored ({type(e).__name__})", "")]
        for label, ok, detail, fix in rows:
            check(label, ok, detail, fix)

    print()
    if passed:
        print("All good — start a new session and the bootstrap will auto-inject. 🎉")
        return 0
    print("Some checks need attention (see fixes above).")
    return 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""UserPromptSubmit hook — when a prompt ASKS ABOUT PAST WORK, suggest `recall`.

WHY: the SessionStart bootstrap teaches recall, but a teach-line is read once,
at minute zero, and the moment it matters is later — the instant a prompt asks
"have we / did we / where is / what did we decide". Measured adoption after the
2026-09-19 hybrid upgrade sharpened that line: 3 real searches in 7 days, zero
on 4 of the last 5 days. Prose at session start is not reaching the decision
point, so the rule becomes a hook that fires AT the decision point.

This hook SUGGESTS. It never blocks and never runs a search itself:
  - stdout on exit 0 is added to the session's context (a nudge the model may
    ignore when it already has the answer in hand).
  - exit code is ALWAYS 0. A hook that wedges a prompt is worse than a missed
    search.

Privacy / isolation invariants (each has a test that fails when broken):
  1. PROMPT TEXT IS NEVER WRITTEN ANYWHERE. The metric log records counts and a
     low-cardinality pattern-family name only — the same discipline as
     recall's own usage log, which deliberately logs counts so that a query
     naming a client never lands in a metrics file.
  2. SILENT IN A PINNED CLIENT/PERSONAL SESSION (when ENGRAM_PIN_DIR is
     set). recall's party scoping is a
     deliberate act; a hook that nudges a pinned session toward a search, or
     names a party slug in injected context, is the cross-domain push that
     client isolation forbids. Global/founder sessions are where adoption is
     the problem, so the nudge lives only there.
  3. NEVER SUGGESTS --party OR --all-parties. Not in any branch.

Tuning bias: a false positive costs ~60 tokens of context and at most one
free local search. A false negative costs the bug this exists to fix. So the
matcher leans toward firing, and the narrowing that IS applied is targeted
(see SUPPRESS_* below) rather than a broad "looks like new work" veto, which
would have swallowed real cases like "write up what we decided last sprint".

Register as a UserPromptSubmit hook — see settings.example.json. Composes with
any other UserPromptSubmit hook; it only appends to stdout.
"""
import datetime
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VAULT = os.environ.get("ENGRAM_VAULT", os.path.expanduser("~/vault"))
RECALL = os.path.join(ROOT, "scripts", "recall.py")
# Counts + a family name only. Never prompt text. (See invariant 1.)
SUGGEST_LOG = os.path.join(VAULT, "machine", "metrics", "recall-suggest.jsonl")
# OPTIONAL per-session domain pin, for setups where a separate guard pins a
# session to one client/personal workspace. Point ENGRAM_PIN_DIR at the
# directory holding `<session-id>.json` files whose "domain" is a list such as
# ["client", "<slug>"] or ["personal"]. UNSET means the deployment has no
# domain concept, and the nudge is allowed everywhere — doctor.py reports that
# state explicitly so an unset var is never a silent loss of suppression.
_PIN_DIR = os.environ.get("ENGRAM_PIN_DIR", "")
_PIN_DIR = os.path.expanduser(_PIN_DIR) if _PIN_DIR else ""
# Rate-limit bookkeeping. Vault-local by default (.recall is the disposable
# cache dir, already skipped by the indexer).
_STATE_DIR = os.path.expanduser(os.environ.get(
    "ENGRAM_SUGGEST_STATE_DIR", os.path.join(VAULT, ".recall", "suggest-state")))

MAX_FIRES_PER_SESSION = int(os.environ.get("ENGRAM_RECALL_SUGGEST_MAX", "3"))
MIN_GAP_SECONDS = int(os.environ.get("ENGRAM_RECALL_SUGGEST_GAP", "600"))

# Retrospective question shapes, grouped into families. The family name is what
# the metric logs, so it must stay low-cardinality and content-free.
# Anchored at a clause boundary (start, or after terminal punctuation / comma /
# conjunction) so a trigger buried mid-sentence in unrelated prose is ignored.
_ANCHOR = r"(?:^|[.?!;:,]\s*|\b(?:and|but|or|so|then|also)\s+)"
FAMILIES = [
    ("prior-action", [
        r"have\s+(?:we|you|i)\b",
        r"has\s+(?:anyone|anybody|it)\b",
        r"did\s+(?:we|you|i)\s+(?:ever|already)\b",
        r"did\s+(?:we|you|i)\b(?!\s+(?:want|need|say\s+to)\b)",
        r"do\s+(?:we|you|i)\s+already\b",
        r"are\s+we\s+already\b",
        r"is\s+there\s+already\b",
    ]),
    ("prior-decision", [
        r"what\s+did\s+we\s+decide\b",
        r"what\s+was\s+(?:our|the)\s+decision\b",
        r"did\s+we\s+decide\b",
        r"what\s+did\s+we\s+settle\s+on\b",
        r"what(?:'s|\s+is)\s+our\s+(?:stance|position|policy)\b",
    ]),
    ("location", [
        r"where\s+(?:is|are)\b",
        r"where(?:'s|\s+did|\s+do)\b",
        r"which\s+(?:file|note|doc|document)\b",
    ]),
    ("prior-state", [
        r"what\s+was\s+the\b",
        r"what\s+did\s+we\s+(?:say|find|measure|learn|use|pick|choose|call)\b",
        r"how\s+did\s+we\b",
        r"what(?:'s|\s+is)\s+the\s+status\s+of\b",
    ]),
    ("recurrence", [
        r"last\s+time\b",
        r"previously\b",
        r"we(?:'ve|\s+have)\s+already\b",
    ]),
]
# re.M so `^` anchors at each LINE start, not just the string start: a
# multi-line prompt whose question sits on its own line ("here is the context\n
# Have we shipped this?") has no punctuation in front of the trigger and was
# silently missed without it.
FAMILIES = [(n, [re.compile(_ANCHOR + p, re.I | re.M) for p in pats])
            for n, pats in FAMILIES]

# The prompt already names recall — nudging is noise.
SUPPRESS_MENTIONS = re.compile(r"\brecall(?:\.py)?\b|\bengram\b", re.I)
# NOTE: an earlier draft also carried a SUPPRESS_FORWARD veto on "should/will/
# would we". Mutation testing killed it: deleting the veto broke no test,
# because a purely forward prompt contains no retrospective trigger and is
# already silent by construction. Its only live effect was on MIXED prompts
# ("should we reuse what we did last time?") — where recall is exactly what
# helps — so the veto was pure false-negative risk and was removed rather than
# retro-fitted with a test that justified it.
# `location` only: a "where is" about CODE is a miss, because recall searches
# vault + memory, not the source tree. This is the single highest-volume false
# positive in a coding session, so it gets a targeted narrowing.
SUPPRESS_CODEISH = re.compile(
    r"\.(?:py|ts|tsx|js|jsx|json|sh|ya?ml|toml|css|html|sql)\b"
    r"|\b(?:function|def|class|method|variable|import|module|package|repo|branch|"
    r"commit|endpoint|env\s+var|config)\b"
    r"|[/~]\w+/", re.I)

BANNER = "[engram/recall]"


def _strip_noncontent(text):
    """Remove fenced code, inline code and quoted lines before matching.

    A pasted traceback, diff or quoted email is data the prompt is asking ABOUT,
    not the prompt's own question, and it is the easiest way to smuggle a
    trigger phrase past the matcher.
    """
    # The ``` rule is defense-in-depth and is currently REDUNDANT: ``` itself
    # supplies backtick pairs, so the inline-code rule below already removes
    # fenced content (mutation M4 survives because of this). Kept explicit so
    # the intent survives any future narrowing of the inline rule; the ~~~
    # rule below is independently load-bearing (mutation M13).
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"~~~.*?~~~", " ", text, flags=re.S)
    text = re.sub(r"`[^`]*`", " ", text)
    text = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith(">"))
    return text


def session_domain(session_id):
    """('client', name) | ('personal',) | None — from the optional pin dir.

    None means "no pinned domain", which is also what an unconfigured
    ENGRAM_PIN_DIR returns, so a deployment without the concept behaves as
    unpinned rather than erroring.
    """
    if not _PIN_DIR:
        return None
    try:
        safe = "".join(c for c in str(session_id) if c.isalnum() or c in "-_.")[:80]
        if not safe:
            return None
        with open(os.path.join(_PIN_DIR, safe + ".json")) as f:
            d = json.load(f).get("domain")
        return tuple(d) if isinstance(d, list) and d else None
    except Exception:
        return None


def classify(prompt):
    """Return a family name, or None. Pure function — the unit under test."""
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    if prompt.lstrip().startswith("/"):        # slash command, not a question
        return None
    body = _strip_noncontent(prompt)
    if not body.strip():
        return None
    if SUPPRESS_MENTIONS.search(body):
        return None
    for name, pats in FAMILIES:
        if any(p.search(body) for p in pats):
            if name == "location" and SUPPRESS_CODEISH.search(body):
                return None
            return name
    return None


def _state_path(session_id):
    safe = "".join(c for c in str(session_id) if c.isalnum() or c in "-_.")[:80]
    return os.path.join(_STATE_DIR, (safe or "nosession") + ".json")


def rate_limit_ok(session_id, now=None):
    """At most MAX_FIRES_PER_SESSION fires, no closer than MIN_GAP_SECONDS.

    A nudge that arrives on every prompt is training to ignore it.
    """
    now = now or datetime.datetime.now()
    path = _state_path(session_id)
    fires = []
    try:
        with open(path) as f:
            fires = json.load(f).get("fires", [])
    except Exception:
        fires = []
    parsed = []
    for t in fires:
        try:
            parsed.append(datetime.datetime.fromisoformat(t))
        except Exception:
            continue
    if len(parsed) >= MAX_FIRES_PER_SESSION:
        return False, "max-per-session"
    if parsed and (now - max(parsed)).total_seconds() < MIN_GAP_SECONDS:
        return False, "too-soon"
    try:
        os.makedirs(_STATE_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"fires": [t.isoformat(timespec="seconds") for t in parsed]
                       + [now.isoformat(timespec="seconds")]}, f)
    except OSError:
        pass            # unable to remember → risk a repeat, never a crash
    return True, None


def log(family, fired, reason=None):
    """Counts + family only. NEVER prompt text (invariant 1)."""
    try:
        os.makedirs(os.path.dirname(SUGGEST_LOG), exist_ok=True)
        rec = {"ts": datetime.datetime.now().isoformat(timespec="seconds"),
               "family": family, "fired": bool(fired)}
        if reason:
            rec["reason"] = reason
        with open(SUGGEST_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass            # a metric must never break a prompt


def message():
    cmd = RECALL.replace(os.path.expanduser("~"), "~", 1)
    return (f"{BANNER} This prompt reads as a question about past work. Before "
            f"answering from memory or re-deriving it, run:\n"
            f'  python3 {cmd} "<a few distinctive words from the question>"\n'
            f"It searches the vault + memory and says explicitly when there is NO "
            f"record. Skip it only if this session's own context already holds the "
            f"answer.")


def main():
    if os.environ.get("ENGRAM_RECALL_SUGGEST") == "0":
        return
    try:
        data = json.load(sys.stdin)
    except Exception:
        return
    prompt = data.get("prompt", "") or ""
    session = data.get("session_id", "") or ""
    family = classify(prompt)
    if not family:
        return                      # no-match prompts log nothing at all
    # Invariant 2: a pinned client/personal session gets no nudge. Logged with
    # the family so the suppression rate is visible, still content-free.
    dom = session_domain(session)
    if dom is not None:
        log(family, False, "pinned-domain")
        return
    ok, why = rate_limit_ok(session)
    if not ok:
        log(family, False, why)
        return
    log(family, True)
    sys.stdout.write(message() + "\n")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass                        # FAIL OPEN — never wedge a prompt
    sys.exit(0)

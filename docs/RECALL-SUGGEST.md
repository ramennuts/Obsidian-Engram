# recall-suggest — nudging `recall` at the moment it matters

`hooks/recall-suggest.py` is a **UserPromptSubmit** hook. When a prompt reads as a
question about past work, it injects one short line telling the session to run
`recall` before answering from memory. It never blocks and never searches.

## Why it exists

The SessionStart bootstrap already teaches `recall`. It is not enough, and that
is measured, not assumed:

| window | real searches | note |
|---|---|---|
| 2026-08-29 → 09-19 | 0 | bootstrap taught it; nothing ran it |
| 2026-09-19 → 09-26 | 3 | teach-line sharpened + hybrid retrieval shipped |

Three searches in seven days, on two of seven days. A teach-line is read once at
minute zero; the moment it matters is later, at the prompt. So the rule moved
from prose to a hook that fires **at the decision point**. This is the
"rules as hooks, not prose" principle applied to the teach-line itself.

## Results so far (2026-09-28 to 2026-12-21)

| | count |
|---|---|
| reminders fired | 23 |
| followed by a search within 15 minutes | 2 |
| all searches in that period | 4 |

By the bar set below (under 50% honoured means fix it or remove it), **this hook is not
working yet**. It is published as an experiment, not a recommendation. It comes from one
person's setup, so your numbers may differ, and `doctor.py` will show you yours.

## What it does

1. Classifies the prompt into one of five retrospective families:
   `prior-action`, `prior-decision`, `location`, `prior-state`, `recurrence`.
2. Stays silent unless it matches, and silent in a pinned client/personal session.
3. Rate-limits to 3 nudges per session, at least 10 minutes apart.
4. Writes one counts-only line to `machine/metrics/recall-suggest.jsonl`.
5. Exits 0, always.

## Invariants (each has a mutation-killed test)

1. **Prompt text is never written anywhere.** The metric log holds a timestamp, a
   family name, a boolean and a reason code. Nothing else. Same discipline as
   `recall`'s own usage log.
2. **Silent in a pinned client/personal session** (when `ENGRAM_PIN_DIR`
   is set; see Wiring). `recall`'s party scoping is a
   deliberate act; nudging a pinned session toward a search is the cross-domain
   push client isolation forbids. Suppressions are logged (content-free) so the
   rate stays visible.
3. **Never suggests `--party` or `--all-parties`** in any branch — asserted
   against the AST, so the docstring explaining the rule cannot satisfy it.
4. **Never exits 2** — the only code that blocks a prompt. Malformed stdin, a
   bare JSON scalar, a non-string prompt, an unwritable metric dir, a corrupt
   state file, a garbage value in either tuning knob: all exit 0 and the nudge
   still goes out where it can. A non-zero exit remains possible for causes
   outside `main()` (a closed stdout pipe measures 120); that is non-blocking but
   loses the nudge. An earlier version of this doc claimed "exit code is always
   0", which was falsifiable.
5. **The metric row is written even when suppressed**, to the global vault log.
   It is content-free — a family name, a boolean and a reason code — which is why
   the board ruled this a wording matter rather than a leak.

## Wiring

Add to the `UserPromptSubmit` array in `~/.claude/settings.json`. It composes
with any other UserPromptSubmit hook, because it only writes stdout:

```json
{
  "type": "command",
  "command": "python3 /Users/you/engram/hooks/recall-suggest.py"
}
```

If your setup pins a session to one client/personal workspace, also set
`ENGRAM_PIN_DIR` in the `env` block to the directory holding the
`<session-id>.json` pin files. **With it unset there is no domain concept and
the nudge can fire in any session** — the doctor reports that state rather than
letting it pass as configured.

## Reading the metric

`python3 scripts/doctor.py` reports three lines once wired:

- `recall nudge hook` — registered or not.
- `recall nudge domain suppression` — active / inactive / misconfigured, naming
  the resolved path and **which source it came from**. It reads the settings `env`
  block (the environment the hook actually runs in), falling back to the doctor's
  own shell and saying so, because a var exported in a shell is not necessarily
  in a GUI-launched hook's environment. It also verifies the path is a readable
  **directory**: an earlier version only checked the variable was non-empty, so a
  typo reported green while suppression was entirely off.
- `recall nudge turn-0 exposure` — how many fires had no session pin yet (see
  invariant 2). This is the number that decides whether the deferred `cwd`-based
  domain signal is worth building.
- `recall nudge fired` — fires in 7 days, plus matched-then-suppressed count.
- `recall nudge honoured` — **the number that decides whether the nudge earns its
  context**: fires followed by an actual search within 15 minutes. Under 50% means
  the nudge is being ignored, and the answer is to fix or remove it, not to
  leave it firing.

## Knobs

| env var | default | effect |
|---|---|---|
| `ENGRAM_RECALL_SUGGEST=0` | unset | disables the hook entirely |
| `ENGRAM_RECALL_SUGGEST_MAX` | 3 | max nudges per session |
| `ENGRAM_RECALL_SUGGEST_GAP` | 600 | min seconds between nudges |
| `ENGRAM_PIN_DIR` | unset | session-pin dir. Unset = no domain concept (fires everywhere). Set but not a readable directory = the hook refuses to fire at all. |
| `ENGRAM_SUGGEST_STATE_DIR` | `<vault>/.recall/suggest-state` | rate-limit bookkeeping |

## Known limits, stated plainly

- **The corpus is hand-built.** `tests/test_recall_suggest.py` proves which
  prompt SHAPES are handled. It is not a sampled field false-positive rate,
  because sampling real prompt history across sessions would cross the
  client-isolation boundary this hook is written to respect. The honest read on
  false positives comes from the `honoured` line after a week of live use.
- **Accepted false negatives are listed** in `ACCEPTED_FALSE_NEGATIVES`
  (e.g. "write a note about what we decided on pricing"). They are recorded so
  the gap is visible rather than discovered later.
- **Three of 32 mutations survive, all redundancies**, each documented at the top
  of the test module: the ``` strip (redundant with the inline-backtick strip),
  `continue` vs `return None` in the location branch (subsumed by family order),
  and one belt-and-braces check in the env parser. An earlier version of this
  file claimed "18/19 mutations killed" — that count was wrong, because the
  harness only tested the mutations its author thought to write. The board's
  audit found 7 survivors it never covered; those are now in the harness.
- **Reviewed by a 5-agent board on 2026-09-26** (two lens-decorrelated reviewers,
  an auditor each, an exec chair). Verdict FIX-THEN-SHIP on 7 gates, all applied.
  The chair's binding sequence: fix the reader, wire, then judge the hook on one
  week of real conversion data against the 3-searches-per-week baseline, on
  alternating on/off weeks, with the kill criterion written down first.

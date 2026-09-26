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
4. **Fails open.** Malformed stdin, a bare JSON scalar, a non-string prompt, an
   unwritable metric dir, a corrupt state file: all exit 0, and the nudge still
   goes out where it can.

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
- `recall nudge domain suppression` — warns when `ENGRAM_PIN_DIR` is unset, so
  an inactive suppression is never silent.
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
| `ENGRAM_PIN_DIR` | unset | session-pin dir; unset disables domain suppression |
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
- **The ``` strip is redundant** with the inline-backtick strip; kept as
  defense-in-depth and documented as such rather than left looking load-bearing.

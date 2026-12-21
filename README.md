# Engram

**A persistent memory system for Claude Code, built on a plain Obsidian vault.**

[![CI](https://github.com/ramennuts/Obsidian-Engram/actions/workflows/ci.yml/badge.svg)](https://github.com/ramennuts/Obsidian-Engram/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
![Core dependencies: none](https://img.shields.io/badge/core%20dependencies-none-success)
![Network calls: none by default](https://img.shields.io/badge/network%20calls-none%20by%20default-success)

An *engram* is the physical trace a single memory leaves in the brain. This repo is
the same idea for a coding agent: a small, durable system that lets [Claude
Code](https://docs.claude.com/en/docs/claude-code) (or any agent that supports hooks
and skills) **resume work across sessions with full context** — instead of waking up
amnesiac every time.

Markdown files are the memory. Around them are a few hooks, two skills, and some small
scripts, organized into **two memory layers** with clear jobs (durable facts vs. live
working state) and the tooling to keep both sharp. The core is plain Python with nothing
to install and no server to run.

**New in v2:** sessions running on the same day can see each other's handoffs, and
`recall` searches everything you've written down. Search uses SQLite's built-in keyword
index, with **optional embeddings that run on your own machine**. Both indexes are
disposable caches you can delete and rebuild from the markdown.

<p align="center">
  <img src="docs/demo.gif" alt="Terminal demo: the doctor reports every check green, the SessionStart hook prints a lean bootstrap of current state, and the archiver keeps finished items while leaving still-live ones in place." width="94%">
</p>

> Built because I was tired of re-explaining my project to Claude Code every morning.
> Engram is the setup that fixed it — and it's all plain files you can read and edit.

**[Two layers](#two-layers-of-memory)** · **[Search](#searching-past-work-recall)** · **[Toolkit](#the-full-toolkit)** · **[Install](#install-5-minutes)** · **[Usage](#usage)** · **[Why not just…](#why-not-just)** · **[FAQ](#faq)** · **[Design notes](docs/design.md)**

---

## The idea

Most "agent memory" is either a giant context dump or a vector store you have to
operate. Engram is neither. It treats a few plain-markdown files as the memory spine
and automates the two moments that matter:

```
  ┌─ end of session ──────────────┐         ┌─ start of next session ──────────┐
  │  /handoff  →  writes a dense   │   ...   │  SessionStart hook  →  injects a  │
  │  handoff into the vault        │         │  LEAN bootstrap of current state  │
  └────────────────────────────────┘         └───────────────────────────────────┘
                     ▲                                          │
                     └──────── the same vault files ◄───────────┘
```

1. **Read on start — automatic.** A `SessionStart` hook injects a *lean* orientation:
   the latest handoff's open items + resume command, the live work-queue headers, and
   a table-of-contents of your ground-truth board. You never tell a session "go read
   the notes" — it already has them.
2. **Write on end — one word.** A `/handoff` skill writes a detailed, structured
   handoff (what shipped, why, dead-ends, open threads, gotchas, rollback, resume
   command) into the vault — which the hook then auto-loads next time.
3. **Stay lean — automatic.** A weekly script archives finished items out of the work
   queue so the injected context stays high-signal as the vault grows.
4. **See the other sessions — automatic.** If several sessions wrote handoffs on the
   same day, the hook injects a short digest of each one, so a new session knows what
   the others were doing.

## Two layers of memory

Engram splits memory by **rate of change** — the thing that makes recall sharp and
context lean. (Full rationale in [docs/memory-architecture.md](docs/memory-architecture.md).)

<p align="center">
  <img src="docs/architecture.svg" alt="Two layers: durable memory (who you are, preferences, project facts, references) is always loaded; working memory (LIVE-STATE, build-queue, handoffs) is injected lean at session start. The session draws on both." width="88%">
</p>

**Layer 1 — Durable memory** (`memory/`): facts true across *all* sessions — who you
are, your preferences, project context, references. One fact per file with typed
frontmatter (`user` / `feedback` / `project` / `reference`), indexed by `MEMORY.md`,
linked with `[[wikilinks]]`. Loaded every session; pruned/consolidated periodically.
Spec: [docs/memory-format.md](docs/memory-format.md) · starter: [`memory-template/`](memory-template).

**Layer 2 — Working memory** (the vault): the state of the work *right now* —
fast-changing, injected lean at session start.

| File | Role |
|------|------|
| `LIVE-STATE.md` | The **verified ground-truth board** — services, config, current state. When an older doc disagrees with it, you verify against the live system. It overrides stale notes. |
| `build-queue.md` | The **work queue** — `## Active items` (current work) and `## Blocked`. Finished items get struck and archived. |
| `handoffs/` | **Dated session handoffs.** The newest is the pickup brief. |

The rule of thumb: *"still true and useful three months from now in an unrelated
session?"* → durable. *"about what we're doing right now?"* → working.

## Searching past work: `recall`

The bootstrap covers what's happening now. `recall` is for everything older:

```bash
python3 scripts/recall.py "what did we decide about retries"
```

It searches the vault and the memory dir, shows how many of your search words each note
matched, and tells you which words appear in no note at all. It works with no install.

To also search by meaning, install the optional local model (needs
[`uv`](https://docs.astral.sh/uv/); downloads `bge-small-en-v1.5` once, then runs offline):

```bash
scripts/install_recall_vectors.sh
python3 scripts/recall.py --rebuild-vectors
```

Measured on 80 questions with known answers, over a real vault of about 760 notes:

| Search | Right note in the top 5 |
|--------|-------------------------|
| Before (every word had to match) | 39% |
| Any word can match, ranked | 69% |
| Plus local embeddings | 79% |

Method, breakdown, and caveats: [docs/RECALL-VECTORS.md](docs/RECALL-VECTORS.md). Several
of the ideas came from reading [NornicDB](https://github.com/orneryd/NornicDB).

**The unsolved part:** agents rarely choose to search. `hooks/recall-suggest.py` is an
optional hook that reminds the agent to run `recall` when you ask about past work. In
about 12 weeks of real use it fired 23 times, and 2 of those were followed by a search
within 15 minutes. Treat it as experimental. Details and results:
[docs/RECALL-SUGGEST.md](docs/RECALL-SUGGEST.md). Ideas are welcome in the issues.

## The full toolkit

| Piece | Layer | What it does |
|-------|-------|--------------|
| `hooks/session-start.py` | both | Injects a lean bootstrap (durable index is already loaded; this adds working state and same-day session digests) at session start. |
| `scripts/recall.py` | both | Searches the vault and memory dir. Keyword search out of the box, plus optional local embeddings. |
| `hooks/recall-suggest.py` | both | Optional, experimental: reminds the agent to run `recall` when a prompt asks about past work. Never blocks. |
| `hooks/pre-compact.py` | working | Optional: saves a checkpoint before Claude Code compacts a long session. |
| `skills/handoff/` | working | `/handoff` writes a detailed session handoff. |
| `skills/reflect/` | both | `/reflect` reviews recent work and *proposes* improvements to memory + workflow (never self-applies). |
| `scripts/archive_finished_queue.py` | working | Conservatively archives finished queue items. |
| `scripts/memory_lint.py` | both | Checks the `memory/` dir for orphans, dangling links, and bad frontmatter. `--vault` also flags stale or oversized vault files. |
| `scripts/compactor.py` | both | Optional daily upkeep: lint, archiving, same-day handoff rollups. Can also have a small Claude model *propose* memory cleanups. Use `--no-llm` to skip that part. |
| `scripts/gen_capabilities.py` | both | Lists your installed skills, agents, and hooks so sessions know what they have. |
| `evals/` | both | Measures whether recall works, including `run_retrieval.py` for search quality on your own questions. |
| `scripts/doctor.py` | both | Verifies the whole setup is wired correctly. |
| `hooks/guard.py` | both | Optional **rules-as-hooks** guard — makes a load-bearing rule deterministic instead of hoping the agent remembers it. |

Everything else in your vault/memory is yours, tied together with wikilinks. Engram only
owns the spine files and the tooling above.

## What's in this repo

```
engram/
├── hooks/
│   ├── session-start.py               # SessionStart hook — lean bootstrap injector
│   ├── recall-suggest.py              # optional reminder to search past work
│   ├── pre-compact.py                 # optional checkpoint before compaction
│   └── guard.py                       # optional rules-as-hooks PreToolUse guard
├── skills/
│   ├── handoff/SKILL.md               # /handoff — writes detailed session handoffs
│   └── reflect/SKILL.md               # /reflect — proposes improvements (never self-applies)
├── scripts/
│   ├── recall.py                      # search the vault + memory
│   ├── recall_vec.py                  # optional local embeddings for recall
│   ├── install_recall_vectors.sh      # installs that optional model
│   ├── compactor.py                   # optional daily upkeep
│   ├── gen_capabilities.py            # inventory of skills, agents, hooks
│   ├── archive_finished_queue.py      # keeps the work queue lean (run weekly)
│   ├── memory_lint.py                 # checks durable-memory integrity
│   └── doctor.py                      # checks your whole setup is wired correctly
├── memory-template/                   # Layer 1 — durable-memory starter (index + examples)
│   ├── MEMORY.md
│   └── user_example.md  feedback_example.md  project_example.md  reference_example.md
├── vault-template/                    # Layer 2 — working-memory skeleton vault
│   ├── LIVE-STATE.md  build-queue.md  00-Index.md  CLAUDE.md
│   └── handoffs/2025-01-15-example-handoff.md
├── evals/                             # recall and search-quality measurements
├── tests/                             # stdlib unittest suite, runs in CI
├── install.sh                         # one-command setup
├── settings.example.json              # env vars + hook registration
└── docs/
    ├── memory-architecture.md         # the two-layer model (start here)
    ├── memory-format.md               # the durable-note spec
    ├── principles.md                  # the six operating principles
    ├── design.md                      # the principles + the mistakes behind them
    ├── RECALL-VECTORS.md              # how search works, with the measurements
    ├── RECALL-SUGGEST.md              # the search reminder hook, with real results
    └── architecture.svg               # the diagram above
```

Verify your install anytime with **`python3 scripts/doctor.py`**.

## Install (5 minutes)

```bash
git clone https://github.com/ramennuts/Obsidian-Engram.git ~/engram
cd ~/engram && ./install.sh            # seeds the vault + memory dir, installs the skills

# …or do it by hand:

# 1. Seed both memory layers:
cp -R ~/engram/vault-template  ~/vault     # Layer 2 — working memory
cp -R ~/engram/memory-template ~/memory    # Layer 1 — durable memory

# 2. Point Engram at them (add to your shell profile to persist):
export ENGRAM_VAULT="$HOME/vault"
export ENGRAM_MEMORY="$HOME/memory"

# 3. Install the skills:
mkdir -p ~/.claude/skills && cp -R ~/engram/skills/handoff ~/engram/skills/reflect ~/.claude/skills/

# 4. Register the SessionStart hook (and optionally the guard): merge the "hooks"
#    block from settings.example.json into ~/.claude/settings.json. The
#    UserPromptSubmit entry (the search reminder) is optional; leave it out if you like.

# 5. (optional) Run the queue archiver weekly. macOS launchd / cron, e.g.:
#    0 7 * * 1  /usr/bin/python3 ~/engram/scripts/archive_finished_queue.py --apply
```

Start a new Claude Code session — you should see the bootstrap context appear
automatically. Type `/handoff` at the end of a session to write the pickup brief for
next time.

> Paths in `settings.example.json` use `/Users/you/...` placeholders — set them to
> your real paths. The scripts read `$ENGRAM_VAULT` (default `~/vault`).

## Usage

- **During a session:** work normally. Reference and update `LIVE-STATE.md` /
  `build-queue.md` as state changes.
- **Finishing an item:** strike its queue header and add a marker —
  `### ~~Build the thing~~ — **DONE 2025-01-20**`. The archiver moves it later.
- **Ending a session:** type `/handoff`. It writes a detailed handoff and (if state
  changed) nudges you to update `LIVE-STATE.md`.
- **Finding older work:** `python3 scripts/recall.py "your question"`, or tell the agent to.
- **Keeping it lean:** run `archive_finished_queue.py` (dry-run by default; `--apply`
  to commit, always backs up first) — or schedule it weekly.

## Design principles (the short version — full notes in [docs/design.md](docs/design.md))

- **Lean injection.** Hook context has a hard size ceiling; over it, the harness
  silently truncates. Inject a summary + pointers, never whole docs.
- **Fail open.** A memory hook must never wedge a session — any error emits nothing
  and exits clean.
- **Conservative archiving.** Only archive items that are *unambiguously* finished;
  err toward keeping. A hidden live item is worse than a little clutter.
- **Verify against live.** The ground-truth board overrides stale docs; re-verify when
  big things ship.

## Why not just…

| Approach | Trade-off Engram avoids |
|----------|-------------------------|
| **A giant `CLAUDE.md` / always-on context** | Grows unbounded, goes stale, and costs tokens every turn. Engram injects a *lean, current* summary at session start and keeps the source files pruned. |
| **A vector database as the memory** | An extra service to run, and your memory lives in a store you can't just open and read. Engram keeps plain markdown as the source of truth. Embeddings are an optional local index on top, and deleting them loses nothing. |
| **Just paste a summary each session** | Manual, easy to forget, inconsistent. Engram automates the read end entirely and makes the write end one command. |
| **Let the agent re-read the repo each time** | Re-derives state it already figured out last session, and misses the *why* behind past decisions. Handoffs capture reasoning and dead-ends, not just code. |

## FAQ

**Does this only work with Claude Code?**
The `/handoff` skill and SessionStart hook use Claude Code's hook/skill format, but the
vault convention and the archiver are agent-agnostic. Any agent that can run a
start-of-session command and write files can use the same loop — adapters welcome.

**Do I have to use Obsidian?**
No. The vault is plain markdown; any editor works. Obsidian just makes browsing and
`[[wikilinking]]` notes pleasant, and the companion
[obsidian-skills](https://github.com/kepano/obsidian-skills) let the agent author
Bases/Canvas natively.

**Won't the injected context get huge over time?**
That's the failure mode Engram is built to prevent. The hook injects a *summary +
pointers* (a few KB, capped), not whole files, and the archiver keeps the work queue
trimmed. The full files are always one `Read` away when the agent needs detail.

**Does anything leave my machine?**
Engram's hooks and `recall` work locally. Three optional pieces are different. Installing
the embedding model downloads it once. `compactor.py` sends some of your notes to Claude
through your own Claude Code login unless you pass `--no-llm`. `evals/run_evals.py` also
runs Claude. See [SECURITY.md](SECURITY.md).

**What if a vault file is missing or malformed?**
The hook fails open — it emits nothing and exits clean, so your session always starts.
Run `python3 scripts/doctor.py` to see what's wired and what's missing.

**How do I keep the queue from filling with finished items?**
Strike a finished item's header and add a marker (`### ~~Thing~~ — **DONE**`); the
archiver moves it to `Auto-archived` on its next run. It's conservative — anything with
an open thread, or merely "superseded," stays put.

## Requirements

- [Claude Code](https://docs.claude.com/en/docs/claude-code) (or another agent with
  SessionStart hooks + skills).
- Python 3.9+ (the core is standard library only, no pip installs).
- Optional: [`uv`](https://docs.astral.sh/uv/), only to install the local embedding model.
- [Obsidian](https://obsidian.md) is optional — the vault is plain markdown and works
  with any editor; Obsidian just makes it nice to browse and link.

## Credits

Inspired by [@kepano](https://github.com/kepano)'s
[obsidian-skills](https://github.com/kepano/obsidian-skills) (great companion install
for authoring Bases/Canvas/Markdown natively). Engram is the memory-loop layer:
hooks + a handoff skill + a self-maintaining queue.

The v2 search work borrowed several ideas from
[NornicDB](https://github.com/orneryd/NornicDB), including fusing keyword and meaning
results and filtering before the top results are cut.

## Star history

If Engram saves you from re-explaining your work each session, a ⭐ helps others find it.

[![Star History Chart](https://api.star-history.com/svg?repos=ramennuts/Obsidian-Engram&type=Date)](https://star-history.com/#ramennuts/Obsidian-Engram&Date)

## License

MIT — see [LICENSE](LICENSE).

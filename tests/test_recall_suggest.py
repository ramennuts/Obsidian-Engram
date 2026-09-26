"""recall-suggest UserPromptSubmit hook (2026-09-26).

Adoption measurement after the 09-19 hybrid upgrade: 3 real searches in 7 days.
The SessionStart teach-line is not reaching the moment a prompt asks about past
work, so the nudge moved into a hook that fires at that moment.

SANDBOX: ENGRAM_VAULT, ENGRAM_PIN_DIR and ENGRAM_SUGGEST_STATE_DIR are
redirected to a temp root
BEFORE the hook module is imported (its metric-log and session-state paths are
resolved at import time), and the resolved paths are then ASSERTED to live under
that root. Without both halves a test run would append to Shane's real
vault metrics dir and the real session-state dir.
"""
import ast
import datetime
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# --- sandbox BEFORE import, then RESTORE -----------------------------------
# The hook resolves its log/state paths at IMPORT time, so the sandbox env has
# to be in place before exec_module. It is then put back: leaving ENGRAM_VAULT
# pointed at a temp dir would silently reconfigure every test module imported
# after this one (pytest shares one process, and this file sorts before
# test_recall_vec / test_retrieval_eval / test_session_start*).
_SANDBOX = tempfile.mkdtemp(prefix="engram-suggest-test-")
_OVERRIDES = {"ENGRAM_VAULT": os.path.join(_SANDBOX, "vault"),
              "ENGRAM_MEMORY": os.path.join(_SANDBOX, "memory"),
              "ENGRAM_PIN_DIR": os.path.join(_SANDBOX, "pins"),
              "ENGRAM_SUGGEST_STATE_DIR": os.path.join(_SANDBOX, "state"),
              "ENGRAM_RECALL_SUGGEST": None}
_SAVED = {k: os.environ.get(k) for k in _OVERRIDES}
for _k, _v in _OVERRIDES.items():
    if _v is None:
        os.environ.pop(_k, None)
    else:
        os.environ[_k] = _v

_HOOK_PATH = os.path.join(ROOT, "hooks", "recall-suggest.py")
_spec = importlib.util.spec_from_file_location("engram_recall_suggest", _HOOK_PATH)
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)

for _k, _v in _SAVED.items():           # hand the process back as we found it
    if _v is None:
        os.environ.pop(_k, None)
    else:
        os.environ[_k] = _v

# --- and ASSERT the sandbox took ------------------------------------------
assert hook.SUGGEST_LOG.startswith(_SANDBOX), hook.SUGGEST_LOG
assert hook._STATE_DIR.startswith(_SANDBOX), hook._STATE_DIR
assert hook._PIN_DIR.startswith(_SANDBOX), hook._PIN_DIR


# =========================================================================
# Labeled corpus.
#
# HONEST LIMITATION: hand-built, not sampled from the operator's real prompt history
# (reading transcripts across sessions would cross the client-isolation
# boundary this hook is written to respect). So it proves which SHAPES are
# handled, not a true field false-positive rate. The negatives are therefore
# chosen as the shapes most likely to break the matcher, not as filler.
# =========================================================================
POSITIVES = [
    ("have we already built a rate limiter?", "prior-action"),
    ("Quick question, did we ever settle the cache eviction thing?", None),
    ("has anyone looked at the migration plan yet?", "prior-action"),
    ("do we already have a retry policy?", "prior-action"),
    ("is there already a guard for this?", "prior-action"),
    ("what did we decide about the retry budget?", "prior-decision"),
    ("did we decide on the queue vs cron question?", None),
    ("where is the deploy key stored?", "location"),
    ("which note has the launch checklist?", "location"),
    ("what was the benchmark result from last week?", "prior-state"),
    ("how did we handle the duplicate-name bug?", "prior-state"),
    ("last time we looked at this, what happened?", "recurrence"),
    ("we've already covered this somewhere, right?", "recurrence"),
    ("remind me, have we signed off on the schema?", None),
]

NEGATIVES = [
    # Shane's own prompt that created this hook — pure forward work.
    "build the hook and run it through the board",
    "should we decide on pricing this week?",
    "do we want to ship this today?",
    "what should we do next?",
    "run the tests and tell me if they pass",
    "write a short summary of this file",
    "/handoff",
    "/reflect please",
    "",
    "   ",
    # "where the", not "where is" — a bug report, not a location question.
    "fix the bug where the parser drops the last row",
    # location family, but about code: recall searches vault+memory, not source.
    "where is the function that parses the manifest?",
    "where is recall.py on disk?",              # also mentions recall
    "where did the import of engram_archive go?",
    "where is the config for the dev server?",
    # A trigger smuggled inside pasted content. NOTE: each of these puts the
    # trigger at a position that WOULD match if stripping were removed (line
    # start, or after punctuation) — an earlier draft used triggers that the
    # clause anchor rejected anyway, so these cases passed without the
    # stripping ever running, and a mutation deleting the stripping survived.
    "explain this traceback:\n```\ndid we decide to assert here\n```",
    "explain:\n~~~\nwhere is the body\n~~~\nplease describe it",
    "> did we decide on this?\nplease draft a reply",
    # These two are the quote cases that the strip rule ACTUALLY earns: the
    # trigger sits after in-line punctuation, so the clause anchor alone does
    # not reject it (in the plain "> did we ..." form the "> " prefix already
    # blocks the anchor, and a mutation deleting the quote strip survived).
    "> we shipped it. did we test it?\nplease draft a reply",
    "> ok. have we shipped it?\ndraft a reply",
    "look at this. `what was the value` needs a type",
    # Only the recall-mention veto catches this one.
    "did we run recall on this yet?",
    # A multi-line slash command: only the slash guard catches this.
    "/code-review\nwhere is the escrow key documented?",
]

# Accepted losses — cases recall WOULD help with that this matcher misses.
# Recorded so the gap is visible rather than discovered later as a surprise.
ACCEPTED_FALSE_NEGATIVES = [
    "write a note about what we decided on retries",
    "remind me what our stance on retries is",
    "summarize our caching situation",
]


class TestCorpus(unittest.TestCase):
    def test_positives_fire(self):
        for prompt, family in POSITIVES:
            got = hook.classify(prompt)
            self.assertIsNotNone(got, f"missed a real question: {prompt!r}")
            if family is not None:
                self.assertEqual(got, family, f"wrong family for {prompt!r}")

    def test_negatives_silent(self):
        for prompt in NEGATIVES:
            self.assertIsNone(hook.classify(prompt),
                              f"false positive on: {prompt!r}")

    def test_accepted_losses_are_still_losses(self):
        """If one of these starts firing, that is an improvement — update the
        list deliberately rather than letting the corpus quietly drift."""
        for prompt in ACCEPTED_FALSE_NEGATIVES:
            self.assertIsNone(hook.classify(prompt),
                              f"{prompt!r} now fires; move it to POSITIVES")


class TestStripping(unittest.TestCase):
    def test_fenced_code_is_not_a_question(self):
        self.assertIsNone(hook.classify("```\ndid we decide\n```"))

    def test_inline_code_is_not_a_question(self):
        self.assertIsNone(hook.classify("check `have we run` in the log"))

    def test_quote_lines_are_not_a_question(self):
        self.assertIsNone(hook.classify("> where is the key\ndraft a reply"))

    def test_question_outside_the_fence_still_fires(self):
        self.assertIsNotNone(
            hook.classify("have we seen this before?\n```\nboom\n```"))


class TestAnchoring(unittest.TestCase):
    def test_midsentence_trigger_without_boundary_is_ignored(self):
        self.assertIsNone(hook.classify("the report where is unclear needs work"))

    def test_after_punctuation_fires(self):
        self.assertIsNotNone(hook.classify("ok. have we done this?"))

    def test_question_on_its_own_line_fires(self):
        """No punctuation in front of the trigger — needs re.M to anchor."""
        self.assertIsNotNone(
            hook.classify("here is some context with no period\n"
                          "have we shipped this already?"))


class TestRateLimit(unittest.TestCase):
    def setUp(self):
        self.sid = "ratelimit-" + os.urandom(4).hex()

    def test_max_three_per_session(self):
        t = datetime.datetime(2026, 9, 26, 10, 0, 0)
        for i in range(3):
            ok, _ = hook.rate_limit_ok(self.sid, now=t + datetime.timedelta(hours=i))
            self.assertTrue(ok, f"fire {i+1} should be allowed")
        ok, why = hook.rate_limit_ok(self.sid, now=t + datetime.timedelta(hours=9))
        self.assertFalse(ok)
        self.assertEqual(why, "max-per-session")

    def test_min_gap_enforced(self):
        t = datetime.datetime(2026, 9, 26, 10, 0, 0)
        ok, _ = hook.rate_limit_ok(self.sid, now=t)
        self.assertTrue(ok)
        ok, why = hook.rate_limit_ok(self.sid, now=t + datetime.timedelta(seconds=60))
        self.assertFalse(ok)
        self.assertEqual(why, "too-soon")

    def test_gap_elapsed_allows_again(self):
        t = datetime.datetime(2026, 9, 26, 10, 0, 0)
        hook.rate_limit_ok(self.sid, now=t)
        ok, _ = hook.rate_limit_ok(self.sid, now=t + datetime.timedelta(seconds=601))
        self.assertTrue(ok)

    def test_sessions_are_independent(self):
        t = datetime.datetime(2026, 9, 26, 10, 0, 0)
        hook.rate_limit_ok(self.sid, now=t)
        ok, _ = hook.rate_limit_ok(self.sid + "-other", now=t)
        self.assertTrue(ok)


class TestNoPartyScoping(unittest.TestCase):
    """Invariant 3 — the suggestion must never push a session at another party."""

    def test_message_has_no_party_flags(self):
        msg = hook.message()
        self.assertNotIn("--party", msg)
        self.assertNotIn("--all-parties", msg)

    def test_source_has_no_party_flags_in_any_branch(self):
        """Strips docstrings/comments and checks EXECUTABLE code, so the prose
        that explains the invariant cannot satisfy or break the test."""
        with open(_HOOK_PATH) as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef,
                                 ast.AsyncFunctionDef, ast.ClassDef)):
                body = getattr(node, "body", None)
                if (body and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)):
                    body.pop(0)
        code = ast.unparse(tree)
        self.assertNotIn("--party", code)
        self.assertNotIn("--all-parties", code)


# =========================================================================
# End-to-end through the REAL entry point (subprocess, stdin JSON), which is
# the only way the pin-file, stdout and exit-code behaviour are actually
# exercised the way the harness will run it.
# =========================================================================
class TestEndToEnd(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.vault = os.path.join(self.root, "vault")
        self.pins = os.path.join(self.root, "pins")
        # Explicit per-test sandbox: os.environ has been restored to the real
        # values by now, so every ENGRAM_*/runtime path is overridden here.
        self.env = dict(os.environ, ENGRAM_VAULT=self.vault,
                        ENGRAM_MEMORY=os.path.join(self.root, "memory"),
                        ENGRAM_PIN_DIR=self.pins,
                        ENGRAM_SUGGEST_STATE_DIR=os.path.join(self.root, "state"))
        self.env.pop("ENGRAM_RECALL_SUGGEST", None)
        assert self.env["ENGRAM_VAULT"].startswith(self.root)
        self.log = os.path.join(self.vault, "machine", "metrics",
                                "recall-suggest.jsonl")

    def run_hook(self, prompt, session="s1", env=None):
        p = subprocess.run(
            [sys.executable, _HOOK_PATH],
            input=json.dumps({"prompt": prompt, "session_id": session}),
            capture_output=True, text=True, env=env or self.env, timeout=30)
        return p

    def pin(self, session, domain):
        os.makedirs(self.pins, exist_ok=True)
        with open(os.path.join(self.pins, session + ".json"), "w") as f:
            json.dump({"domain": domain}, f)

    def log_lines(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [json.loads(x) for x in f if x.strip()]

    # --- behaviour ---
    def test_fires_and_exits_zero(self):
        p = self.run_hook("have we already built the rate limiter?")
        self.assertEqual(p.returncode, 0)
        self.assertIn("[engram/recall]", p.stdout)
        self.assertIn("recall.py", p.stdout)

    def test_silent_on_unrelated_prompt(self):
        p = self.run_hook("build the hook and run it through the board")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout.strip(), "")
        self.assertEqual(self.log_lines(), [], "no-match prompts must log nothing")

    # --- invariant 2: pinned sessions ---
    def test_client_pinned_session_is_silent(self):
        self.pin("cs1", ["client", "acme"])
        p = self.run_hook("have we already built the rate limiter?", session="cs1")
        self.assertEqual(p.stdout.strip(), "", "nudged inside a pinned client session")
        rows = self.log_lines()
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["fired"])
        self.assertEqual(rows[0]["reason"], "pinned-domain")

    def test_personal_pinned_session_is_silent(self):
        self.pin("ps1", ["personal"])
        p = self.run_hook("what did we decide about the cache?", session="ps1")
        self.assertEqual(p.stdout.strip(), "")

    def test_unpinned_session_fires(self):
        p = self.run_hook("what did we decide about pricing?", session="free1")
        self.assertIn("[engram/recall]", p.stdout)

    # --- invariant 1: no prompt text anywhere ---
    def test_log_never_contains_prompt_text(self):
        token = "ZQXSECRETTOKEN42"
        for sess, dom in (("a1", None), ("a2", ["client", "acme"])):
            if dom:
                self.pin(sess, dom)
            self.run_hook(f"have we already shipped {token}?", session=sess)
        with open(self.log) as f:
            raw = f.read()
        self.assertNotIn(token, raw)
        self.assertNotIn("shipped", raw)
        for row in self.log_lines():
            self.assertLessEqual(set(row), {"ts", "family", "fired", "reason"})

    def test_stdout_never_echoes_the_prompt(self):
        token = "ZQXSECRETTOKEN42"
        p = self.run_hook(f"have we already shipped {token}?")
        self.assertNotIn(token, p.stdout)

    def test_unset_pin_dir_means_no_domain_suppression(self):
        """Documented fail-open: with ENGRAM_PIN_DIR unset there is no domain
        concept, so a pin file elsewhere on disk is NOT consulted and the nudge
        fires. doctor.py reports this state (see TestDoctorReader)."""
        self.pin("nopin1", ["client", "acme"])
        env = dict(self.env)
        env.pop("ENGRAM_PIN_DIR")
        p = self.run_hook("have we already built the rate limiter?",
                          session="nopin1", env=env)
        self.assertIn("[engram/recall]", p.stdout)

    # --- kill switch + fail-open ---
    def test_kill_switch(self):
        env = dict(self.env, ENGRAM_RECALL_SUGGEST="0")
        p = self.run_hook("have we already built the rate limiter?", env=env)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout.strip(), "")

    def test_malformed_stdin_fails_open(self):
        p = subprocess.run([sys.executable, _HOOK_PATH], input="not json{{",
                           capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout.strip(), "")

    def test_empty_stdin_fails_open(self):
        p = subprocess.run([sys.executable, _HOOK_PATH], input="",
                           capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(p.returncode, 0)

    def test_bare_json_scalar_fails_open(self):
        """Valid JSON that is not an object: json.load SUCCEEDS, then .get
        raises. This is the only input that actually reaches the outermost
        fail-open net, which a mutation to `raise` otherwise survived."""
        p = subprocess.run([sys.executable, _HOOK_PATH], input="123",
                           capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout.strip(), "")

    def test_non_string_prompt_fails_open(self):
        p = subprocess.run([sys.executable, _HOOK_PATH],
                           input=json.dumps({"prompt": 42, "session_id": "n1"}),
                           capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout.strip(), "")

    def test_missing_prompt_key_fails_open(self):
        p = subprocess.run([sys.executable, _HOOK_PATH], input=json.dumps({"x": 1}),
                           capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout.strip(), "")

    def test_unwritable_metric_dir_still_suggests(self):
        """A broken metric must not cost the nudge (nor raise)."""
        env = dict(self.env, ENGRAM_VAULT="/proc/nonexistent-engram")
        p = self.run_hook("have we already built the rate limiter?", env=env)
        self.assertEqual(p.returncode, 0)
        self.assertIn("[engram/recall]", p.stdout)

    def test_corrupt_state_file_fails_open_to_firing(self):
        d = os.path.join(self.root, "state")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "corrupt1.json"), "w") as f:
            f.write("{{{not json")
        p = self.run_hook("have we already done this?", session="corrupt1")
        self.assertIn("[engram/recall]", p.stdout)

    def test_rate_limit_applies_end_to_end(self):
        first = self.run_hook("have we already done this?", session="rl-e2e")
        self.assertIn("[engram/recall]", first.stdout)
        second = self.run_hook("did we ever decide that?", session="rl-e2e")
        self.assertEqual(second.stdout.strip(), "", "second nudge inside the gap")
        rows = [r for r in self.log_lines() if not r["fired"]]
        self.assertTrue(any(r["reason"] == "too-soon" for r in rows))


if __name__ == "__main__":
    unittest.main()


# =========================================================================
# The reader. A metric nothing looks at is a fail-open dressed as a control,
# so doctor.py grew a suggest_health() line — and it gets the same treatment.
# =========================================================================
_DOC_SPEC = importlib.util.spec_from_file_location(
    "engram_doctor_reader", os.path.join(ROOT, "scripts", "doctor.py"))
doctor = importlib.util.module_from_spec(_DOC_SPEC)
_DOC_SPEC.loader.exec_module(doctor)


class TestDoctorReader(unittest.TestCase):
    NOW = 1790000000.0        # fixed clock so the 7-day window is deterministic

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.vault = os.path.join(self.root, "vault")
        self.metrics = os.path.join(self.vault, "machine", "metrics")
        os.makedirs(self.metrics)
        self.settings = os.path.join(self.root, "settings.json")

    def write_settings(self, registered):
        cmd = ("python3 /x/hooks/recall-suggest.py" if registered
               else "python3 /x/hooks/capture-shared-media.py")
        with open(self.settings, "w") as f:
            json.dump({"hooks": {"UserPromptSubmit": [{"hooks": [
                {"type": "command", "command": cmd}]}]}}, f)

    def write_log(self, name, rows):
        with open(os.path.join(self.metrics, name), "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def ts(self, offset_seconds):
        return datetime.datetime.fromtimestamp(
            self.NOW + offset_seconds).strftime("%Y-%m-%dT%H:%M:%S")

    def health(self):
        return doctor.suggest_health(vault=self.vault, now=self.NOW,
                                     settings=self.settings)

    def labels(self):
        return {label: (ok, detail) for label, ok, detail, _ in self.health()}

    def test_unregistered_hook_warns(self):
        self.write_settings(registered=False)
        rows = self.health()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1], "warn")
        self.assertIn("NOT registered", rows[0][2])

    def test_missing_settings_warns(self):
        rows = self.health()          # no settings file at all
        self.assertEqual(rows[0][1], "warn")

    def test_registered_without_log_warns_softly(self):
        self.write_settings(registered=True)
        got = self.labels()          # by label: a pin-dir line may precede it
        self.assertEqual(got["recall nudge hook"][0], "warn")
        self.assertIn("no fires logged", got["recall nudge hook"][1])

    def test_zero_fires_warns(self):
        self.write_settings(registered=True)
        self.write_log("recall-suggest.jsonl", [
            {"ts": self.ts(-3600), "family": "location", "fired": False,
             "reason": "pinned-domain"}])
        got = self.labels()
        self.assertEqual(got["recall nudge fired"][0], "warn")
        self.assertIn("0 fires", got["recall nudge fired"][1])

    def test_converted_fire_counts_as_honoured(self):
        self.write_settings(registered=True)
        self.write_log("recall-suggest.jsonl", [
            {"ts": self.ts(-3600), "family": "prior-action", "fired": True}])
        self.write_log("recall-usage.jsonl", [
            {"ts": self.ts(-3540), "hits": 8, "keyword_hits": 20}])  # +60s
        got = self.labels()
        self.assertIs(got["recall nudge honoured"][0], True)
        self.assertIn("1/1", got["recall nudge honoured"][1])

    def test_search_outside_the_window_is_not_a_conversion(self):
        self.write_settings(registered=True)
        self.write_log("recall-suggest.jsonl", [
            {"ts": self.ts(-7200), "family": "prior-action", "fired": True}])
        self.write_log("recall-usage.jsonl", [
            {"ts": self.ts(-1800), "hits": 8}])        # +90 min, far too late
        got = self.labels()
        self.assertEqual(got["recall nudge honoured"][0], "warn")
        self.assertIn("0/1", got["recall nudge honoured"][1])

    def test_search_before_the_fire_is_not_a_conversion(self):
        """Ordering matters: a search that already happened cannot have been
        caused by a nudge that came after it."""
        self.write_settings(registered=True)
        self.write_log("recall-suggest.jsonl", [
            {"ts": self.ts(-3600), "family": "prior-action", "fired": True}])
        self.write_log("recall-usage.jsonl", [
            {"ts": self.ts(-3660), "hits": 8}])        # 60s BEFORE the fire
        got = self.labels()
        self.assertIn("0/1", got["recall nudge honoured"][1])

    def test_rows_older_than_seven_days_are_ignored(self):
        self.write_settings(registered=True)
        self.write_log("recall-suggest.jsonl", [
            {"ts": self.ts(-30 * 86400), "family": "prior-action", "fired": True}])
        got = self.labels()
        self.assertIn("0 fires", got["recall nudge fired"][1])

    def test_corrupt_lines_are_skipped_not_fatal(self):
        self.write_settings(registered=True)
        with open(os.path.join(self.metrics, "recall-suggest.jsonl"), "w") as f:
            f.write("{{{garbage\n")
            f.write(json.dumps({"ts": self.ts(-3600), "family": "prior-action",
                                "fired": True}) + "\n")
        got = self.labels()
        self.assertIn("1 time(s)", got["recall nudge fired"][1])

    def test_missing_usage_log_is_not_fatal(self):
        self.write_settings(registered=True)
        self.write_log("recall-suggest.jsonl", [
            {"ts": self.ts(-3600), "family": "prior-action", "fired": True}])
        got = self.labels()          # no recall-usage.jsonl written at all
        self.assertEqual(got["recall nudge honoured"][0], "warn")

    def test_unset_pin_dir_is_reported_as_inactive_suppression(self):
        """The fail-open must be visible, not assumed."""
        self.write_settings(registered=True)
        saved = os.environ.pop("ENGRAM_PIN_DIR", None)
        try:
            got = self.labels()
        finally:
            if saved is not None:
                os.environ["ENGRAM_PIN_DIR"] = saved
        self.assertIn("recall nudge domain suppression", got)
        self.assertEqual(got["recall nudge domain suppression"][0], "warn")

    def test_configured_pin_dir_reports_no_warning(self):
        self.write_settings(registered=True)
        os.environ["ENGRAM_PIN_DIR"] = os.path.join(self.root, "pins")
        try:
            got = self.labels()
        finally:
            os.environ.pop("ENGRAM_PIN_DIR", None)
        self.assertNotIn("recall nudge domain suppression", got)

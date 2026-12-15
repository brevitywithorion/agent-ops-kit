"""Unit tests for the deterministic checker rule types and the model-review parser."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from agentops.checker import load_rules, run_deterministic, run_llm  # noqa: E402

REC = {"id": "C-1", "name": "Logan B.", "balance": "1473.11", "flags": "", "timezone": "America/Chicago"}


def ids(fails):
    return [f["rule_id"] for f in fails]


class RuleTypes(unittest.TestCase):
    def test_required_phrase_fills_record_fields(self):
        checks = [{"id": "R1", "type": "required_phrase", "phrases_any": ["Hi {first}"]}]
        self.assertEqual(run_deterministic(checks, REC, {"body": "Hi Logan, quick note."}), [])
        self.assertEqual(ids(run_deterministic(checks, REC, {"body": "Hello there."})), ["R1"])

    def test_banned_phrase_is_case_insensitive(self):
        checks = [{"id": "B1", "type": "banned_phrase", "phrases": ["final notice"]}]
        self.assertEqual(ids(run_deterministic(checks, REC, {"body": "This is your FINAL NOTICE."})), ["B1"])
        self.assertEqual(run_deterministic(checks, REC, {"body": "Just checking in."}), [])

    def test_regex_banned(self):
        checks = [{"id": "X1", "type": "regex_banned", "pattern": r"\barrest(ed)?\b", "label": "threat"}]
        fails = run_deterministic(checks, REC, {"body": "You could be arrested."})
        self.assertEqual(ids(fails), ["X1"])
        self.assertIn("threat", fails[0]["reason"])

    def test_hours_window_and_format(self):
        checks = [{"id": "H1", "type": "hours", "field": "send_time_local", "start": "08:00", "end": "21:00"}]
        self.assertEqual(run_deterministic(checks, REC, {"send_time_local": "10:30"}), [])
        self.assertEqual(ids(run_deterministic(checks, REC, {"send_time_local": "21:30"})), ["H1"])
        self.assertEqual(ids(run_deterministic(checks, REC, {"send_time_local": "7am"})), ["H1"])

    def test_flag_block(self):
        checks = [{"id": "F1", "type": "flag_block", "flags": ["cease", "dnc"]}]
        self.assertEqual(ids(run_deterministic(checks, dict(REC, flags="DNC; other"), {"body": "hi"})), ["F1"])
        self.assertEqual(run_deterministic(checks, REC, {"body": "hi"}), [])

    def test_amount_match(self):
        checks = [{"id": "A1", "type": "amount_match", "record_field": "balance"}]
        self.assertEqual(run_deterministic(checks, REC, {"body": "Your balance is $1,473.11."}), [])
        self.assertEqual(run_deterministic(checks, REC, {"body": "You owe 1473.11 USD."}), [])
        self.assertEqual(ids(run_deterministic(checks, REC, {"body": "Your balance is $1,500.00."})), ["A1"])

    def test_max_len(self):
        checks = [{"id": "L1", "type": "max_len", "field": "subject", "max": 10}]
        self.assertEqual(run_deterministic(checks, REC, {"subject": "Short"}), [])
        self.assertEqual(ids(run_deterministic(checks, REC, {"subject": "Much too long a subject"})), ["L1"])

    def test_when_condition_skips_rule(self):
        checks = [{"id": "W1", "type": "banned_phrase", "phrases": ["hi"], "when": {"field": "flags", "contains_any": ["vip"]}}]
        self.assertEqual(run_deterministic(checks, REC, {"body": "hi"}), [])
        self.assertEqual(ids(run_deterministic(checks, dict(REC, flags="vip"), {"body": "hi"})), ["W1"])

    def test_llm_rules_are_skipped_by_deterministic_pass(self):
        checks = [{"id": "T1", "type": "llm", "prompt": "tone"}]
        self.assertEqual(run_deterministic(checks, REC, {"body": "anything"}), [])

    def test_unknown_rule_type_raises(self):
        with self.assertRaises(ValueError):
            run_deterministic([{"id": "U1", "type": "nope"}], REC, {"body": "x"})


class FakeProvider:
    def __init__(self, reply):
        self.reply = reply

    def ask(self, key, messages, fallback):
        return self.reply, "fake"


class ModelReview(unittest.TestCase):
    CHECKS = [{"id": "T1", "type": "llm", "prompt": "Is the tone calm?"}]

    def review(self, reply):
        fails, _ = run_llm(self.CHECKS, REC, {"subject": "s", "body": "b"}, FakeProvider(reply), "k", "")
        return ids(fails)

    def test_only_json_true_passes_and_bad_json_fails(self):
        self.assertEqual(self.review('{"pass": true, "reason": "ok"}'), [])
        self.assertEqual(self.review('{"pass": "true", "reason": "string, not bool"}'), ["T1"])
        self.assertEqual(self.review('{"reason": "no pass key"}'), ["T1"])
        self.assertEqual(self.review("looks fine to me"), ["T1"])


class BundledPacks(unittest.TestCase):
    def test_every_pack_rulebook_loads(self):
        for pack in ("collections", "support", "sales"):
            _, checks = load_rules(os.path.join(ROOT, "packs", pack, "rules.md"))
            self.assertTrue(checks, pack)
            for c in checks:
                self.assertIn("id", c)
                self.assertIn("type", c)


if __name__ == "__main__":
    unittest.main()

"""Deterministic-first checker.

Rules live in the pack's rules.md: a readable table for people, plus one fenced
yaml block (the first block that starts with "checks:") for the machine.
Deterministic checks run first. The LLM pass (tone, false urgency) only runs when
every deterministic check passed, so cheap, certain rules are never left to a model.
"""
import re

import yaml

from .util import FENCE, fill, flags_of, parse_json_reply, when_ok

# Money in a draft: a dollar-sign amount, a number with two decimals, or a number followed by dollars or USD.
AMOUNT_RE = re.compile(
    r"\$\s?([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
    r"|(?<![0-9.,])([0-9][0-9,]*\.[0-9]{2})(?![0-9])"
    r"|(?<![0-9.,])([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:dollars?|usd)\b",
    re.I,
)


def load_rules(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    pattern = re.compile(re.escape(FENCE) + r"yaml\n(.*?)" + re.escape(FENCE), re.S)
    for block in pattern.findall(text):
        data = yaml.safe_load(block)
        if isinstance(data, dict) and "checks" in data:
            return text, data["checks"]
    raise ValueError("%s has no fenced yaml block with a checks: list" % path)


def human_rules(text):
    """rules.md minus the machine block, for model prompts."""
    pattern = re.compile(re.escape(FENCE) + r"yaml\n.*?" + re.escape(FENCE), re.S)
    return pattern.sub("", text).strip()


def _field(draft, name):
    return str(draft.get(name, "") or "")


def run_deterministic(checks, rec, draft):
    """Return a list of failures: dicts with rule_id and reason."""
    fails = []
    for c in checks:
        if c["type"] == "llm" or not when_ok(c.get("when"), rec):
            continue
        rid, t = c["id"], c["type"]
        field = c.get("field", "body")
        text = _field(draft, field)
        low = text.lower()
        if t == "required_phrase":
            phrases = [fill(p, rec).lower() for p in c["phrases_any"]]
            if not any(p in low for p in phrases):
                fails.append({"rule_id": rid, "reason": "missing required language (any of: %s)" % "; ".join(phrases)})
        elif t == "banned_phrase":
            hits = [p for p in c["phrases"] if p.lower() in low]
            if hits:
                fails.append({"rule_id": rid, "reason": "banned language: %s" % ", ".join(repr(h) for h in hits)})
        elif t == "regex_banned":
            m = re.search(c["pattern"], text, re.I)
            if m:
                fails.append({"rule_id": rid, "reason": "%s (matched %r)" % (c.get("label", "banned pattern"), m.group(0))})
        elif t == "hours":
            hhmm = text.strip()
            ok = bool(re.fullmatch(r"\d{2}:\d{2}", hhmm)) and c["start"] <= hhmm <= c["end"]
            if not ok:
                fails.append({"rule_id": rid, "reason": "send time %r local is outside %s-%s (%s)" % (hhmm, c["start"], c["end"], rec.get("timezone", "?"))})
        elif t == "flag_block":
            hit = flags_of(rec) & {f.lower() for f in c["flags"]}
            if hit:
                fails.append({"rule_id": rid, "reason": "record is flagged %s; no outreach allowed" % ", ".join(sorted(hit))})
        elif t == "amount_match":
            try:
                truth = round(float(rec[c["record_field"]]), 2)
            except (KeyError, ValueError):
                truth = None
            for groups in AMOUNT_RE.findall(text):
                m = next(g for g in groups if g)
                val = round(float(m.replace(",", "")), 2)
                if truth is None or abs(val - truth) > 0.005:
                    fails.append({"rule_id": rid, "reason": "amount $%s does not match the record (%s)" % (m, truth)})
                    break
        elif t == "max_len":
            if len(text) > int(c["max"]):
                fails.append({"rule_id": rid, "reason": "%d characters, limit is %s" % (len(text), c["max"])})
        else:
            raise ValueError("unknown check type %r in rule %s" % (t, rid))
    return fails


def run_llm(checks, rec, draft, provider, key_prefix, rules_text):
    """LLM-judged checks. Returns (fails, sources)."""
    fails, sources = [], []
    for c in checks:
        if c["type"] != "llm" or not when_ok(c.get("when"), rec):
            continue
        messages = [
            {"role": "system", "content": "You are a strict compliance reviewer. Reply with JSON only: {\"pass\": true|false, \"reason\": \"one short sentence\"}."},
            {
                "role": "user",
                "content": "Rule %s: %s\n\nDraft subject: %s\nDraft body:\n%s\n\nDoes the draft pass this rule?"
                % (c["id"], c["prompt"], draft.get("subject", ""), draft.get("body", "")),
            },
        ]
        text, src = provider.ask(
            "%s:%s" % (key_prefix, c["id"]),
            messages,
            lambda: '{"pass": true, "reason": "mock reviewer: no tone issue found (offline template, not a model judgment)"}',
        )
        sources.append(src)
        try:
            verdict = parse_json_reply(text)
            # Only a real JSON true passes: "false", "no", 0, null and a missing key all fail.
            if verdict.get("pass") is not True:
                fails.append({"rule_id": c["id"], "reason": str(verdict.get("reason", "failed model review"))})
        except (ValueError, TypeError, AttributeError):
            fails.append({"rule_id": c["id"], "reason": "reviewer reply was not valid JSON, treated as a fail"})
    return fails, sources

"""The agent-team engine. Pack-agnostic: everything scenario-specific lives in packs/<name>/.

Five roles, same for every pack:
  intake   - scores and orders the queue, one-line reason per record
  risk     - screens records before any outreach; escalates sensitive ones to a human
  drafter  - writes the first-touch message
  checker  - deterministic rules first, then an LLM tone pass; cites a rule id
  reporter - writes run.json and scorecard.md
A draft that fails the checker goes back to the drafter once. If it fails again,
the risk role escalates it to a human. Nothing is ever sent: ready drafts are only listed.
"""
import concurrent.futures
import datetime
import json
import os
import time

import yaml

from .checker import human_rules, load_rules, run_deterministic, run_llm
from .provider import BudgetExceeded, Provider
from .util import fill, flags_of, parse_json_reply, read_csv, summarize, when_ok

ROLE_ORDER = ["intake", "risk", "drafter", "checker", "reporter"]


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def load_yaml(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_pack(pack_dir):
    roles = load_yaml(os.path.join(pack_dir, "roles.yaml"))
    esc = load_yaml(os.path.join(pack_dir, "escalation.yaml"))
    rules_text, checks = load_rules(os.path.join(pack_dir, "rules.md"))
    plants = load_yaml(os.path.join(pack_dir, "plants.yaml"), {}) or {}
    if not roles or not esc:
        raise SystemExit("pack %s needs roles.yaml and escalation.yaml" % pack_dir)
    ids = [c["id"] for c in checks]
    if len(ids) != len(set(ids)):
        raise SystemExit("duplicate rule ids in rules.md")
    return {"roles": roles, "esc": esc, "rules_text": rules_text, "checks": checks, "plants": plants}


def score(rec, spec):
    total = 0.0
    for item in spec or []:
        if "when" in item and not when_ok(item["when"], rec):
            continue
        if "field" in item:
            try:
                v = float(rec.get(item["field"], 0) or 0)
            except ValueError:
                v = 0.0
            v = v / float(item.get("divide", 1))
            if "cap" in item:
                v = min(v, float(item["cap"]))
            total += v * float(item.get("weight", 1))
        else:
            total += float(item.get("add", 0))
    return round(total, 2)


def _clean(text):
    lines = [" ".join(line.split()) for line in str(text).split("\n")]
    return "\n".join(lines).strip()


def mock_draft(roles, rec):
    spec = roles["drafter"]["mock"]
    extras = {}
    for name, ex in (spec.get("extras") or {}).items():
        if "map" in ex:
            key = str(rec.get(ex["field"], "")).lower()
            extras[name] = fill(ex["map"].get(key, ex.get("default", "")), rec)
        else:
            extras[name] = fill(ex["text"], rec) if when_ok(ex.get("when"), rec) else fill(ex.get("else", ""), rec)
    merged = dict(rec)
    merged.update(extras)
    return {
        "subject": _clean(fill(spec.get("subject", ""), merged)),
        "body": _clean(fill(spec["body"], merged)),
        "send_at_local": spec.get("send_at_local", "10:00"),
    }


def public_record(rec, roles):
    keys = roles.get("prompt_fields") or list(rec.keys())
    return {k: rec.get(k, "") for k in keys}


class Run:
    def __init__(self, pack, pack_dir, data_path, out_dir, mock, canonical_dir):
        self.pack = pack
        self.cfg = load_pack(pack_dir)
        self.records = read_csv(data_path)
        self.out_dir = out_dir
        self.provider = Provider(canonical_dir, mock)
        self.mock = mock
        self.errors = []
        self.data_path = data_path

    # helpers ------------------------------------------------------------
    def step(self, steps, rec_id, role, input_summary, output, verdict=None, rule_id=None, handoff_to=None, **extra):
        s = {
            "pack": self.pack,
            "record_id": rec_id,
            "role": role,
            "input_summary": input_summary,
            "output": output,
            "verdict": verdict,
            "rule_id": rule_id,
            "handoff_to": handoff_to,
            "timestamp": now(),
        }
        s.update(extra)
        steps.append(s)
        return s

    def intake(self):
        roles = self.cfg["roles"]
        spec = roles["intake"]
        scored = [(score(r, spec.get("score")), r) for r in self.records]
        scored.sort(key=lambda x: (-x[0], x[1]["id"]))
        lines = [
            {"id": r["id"], "score": s, "summary": summarize(r, spec.get("summary_fields", []))}
            for s, r in scored
        ]
        messages = [
            {"role": "system", "content": spec["system"]},
            {
                "role": "user",
                "content": "The queue below is already scored by formula (higher = work first). "
                "For every id write one short reason (max 14 words) a human lead would accept. "
                "Reply with JSON only: {\"reasons\": {\"<id>\": \"<reason>\"}}.\n\n"
                + "\n".join("%s | score %s | %s" % (x["id"], x["score"], x["summary"]) for x in lines),
            },
        ]

        def fallback():
            return json.dumps({"reasons": {r["id"]: fill(spec["mock_reason"], r) for _, r in scored}})

        text, src = self.provider.ask("intake:queue", messages, fallback)
        try:
            reasons = parse_json_reply(text).get("reasons", {})
        except (ValueError, TypeError):
            self.errors.append({"record_id": "queue", "role": "intake", "error": "intake reply was not JSON; used formula reasons"})
            reasons = json.loads(fallback())["reasons"]
        return scored, reasons, src

    def judgment(self, rec):
        roles, esc = self.cfg["roles"], self.cfg["esc"]
        messages = [
            {"role": "system", "content": roles["risk"]["system"]},
            {
                "role": "user",
                "content": esc["judgment_prompt"].strip()
                + "\n\nRecord (synthetic):\n"
                + json.dumps(public_record(rec, roles), indent=1)
                + "\n\nReply with JSON only: {\"escalate\": true|false, \"reason\": \"one short sentence\"}.",
            },
        ]
        text, src = self.provider.ask(
            "risk:%s" % rec["id"],
            messages,
            lambda: '{"escalate": false, "reason": "No keyword trigger matched. (Offline template: no model judgment was made.)"}',
        )
        return parse_json_reply(text), src

    def draft(self, rec, attempt, feedback, prev):
        roles = self.cfg["roles"]
        d = roles["drafter"]
        user = (
            "Write the %s message for this record.\n\nRecord (synthetic):\n%s\n\nRulebook (your draft will be checked against it):\n%s\n\n%s\n\n"
            "Reply with JSON only: {\"subject\": \"...\", \"body\": \"...\", \"send_at_local\": \"HH:MM\"} "
            "where send_at_local is the planned send time in the recipient's local time, 24-hour clock."
            % (rec.get("channel", "email"), json.dumps(public_record(rec, roles), indent=1), human_rules(self.cfg["rules_text"]), d.get("instructions", "").strip())
        )
        if feedback:
            user += "\n\nYour previous draft failed review:\n" + "\n".join("- %s: %s" % (f["rule_id"], f["reason"]) for f in feedback)
            user += "\nPrevious draft:\n" + json.dumps(prev, indent=1) + "\nFix every issue and return the full corrected draft."
        messages = [{"role": "system", "content": d["system"]}, {"role": "user", "content": user}]
        text, src = self.provider.ask(
            "drafter:%s:%d" % (rec["id"], attempt), messages, lambda: json.dumps(mock_draft(roles, rec))
        )
        out = parse_json_reply(text)
        return {
            "subject": str(out.get("subject", "")),
            "body": str(out.get("body", "")),
            "send_at_local": str(out.get("send_at_local", "")),
        }, src

    # pipeline -----------------------------------------------------------
    def process(self, rec, rank, n, sc, reason, intake_src):
        roles, esc, checks = self.cfg["roles"], self.cfg["esc"], self.cfg["checks"]
        steps = []
        rid = rec["id"]
        summ = summarize(rec, roles["intake"].get("summary_fields", []))
        oc = {
            "record_id": rid,
            "rank": rank,
            "score": sc,
            "flags": sorted(flags_of(rec)),
            "disposition": None,
            "escalated_by": None,
            "reason": "",
            "no_contact": False,
            "attempts": 0,
            "first_pass": None,
            "injected": False,
            "rule_ids_failed": [],
            "final_draft": None,
        }
        self.step(steps, rid, "intake", summ, "Rank %d of %d, score %s. %s" % (rank, n, sc, reason), "queued", None, "risk", source=intake_src)

        # 1) risk screen: hard triggers first
        for trig in esc.get("triggers", []):
            if when_ok(trig["when"], rec):
                oc.update(disposition="escalated", escalated_by="risk:rule", reason=trig["reason"], no_contact=bool(trig.get("no_contact")))
                msg = "Escalate to the human queue: %s." % trig["reason"]
                if trig.get("no_contact"):
                    msg += " No outreach of any kind."
                self.step(steps, rid, "risk", summ, msg, "escalate", trig["id"], "human", source="rule")
                return steps, oc
        # 2) judgment pass for things keywords miss
        if esc.get("judgment_prompt"):
            try:
                j, src = self.judgment(rec)
            except BudgetExceeded as exc:
                return self._error(steps, oc, rid, summ, "risk", str(exc))
            except (ValueError, TypeError, RuntimeError) as exc:
                return self._error(steps, oc, rid, summ, "risk", "judgment failed: %s" % exc)
            if j.get("escalate"):
                oc.update(disposition="escalated", escalated_by="risk:judgment", reason=str(j.get("reason", "")))
                self.step(steps, rid, "risk", summ, "Escalate to the human queue: %s" % j.get("reason", ""), "escalate", "ESC-JUDGMENT", "human", source=src)
                return steps, oc
            self.step(steps, rid, "risk", summ, "Clear for outreach. %s" % j.get("reason", ""), "clear", None, "drafter", source=src)

        # 3) draft -> check, one retry
        feedback, prev, fails = None, None, []
        for attempt in (1, 2):
            oc["attempts"] = attempt
            plant = self.cfg["plants"].get(rid) if attempt == 1 else None
            if plant:
                draft = mock_draft(roles, rec)
                for k in ("subject", "body", "send_at_local"):
                    if k in plant:
                        draft[k] = _clean(fill(plant[k], rec)) if k != "send_at_local" else plant[k]
                src = "planted"
                oc["injected"] = True
            else:
                try:
                    draft, src = self.draft(rec, attempt, feedback, prev)
                except BudgetExceeded as exc:
                    return self._error(steps, oc, rid, summ, "drafter", str(exc))
                except (ValueError, TypeError, RuntimeError) as exc:
                    return self._error(steps, oc, rid, summ, "drafter", "draft failed: %s" % exc)
            note = " (planted flaw: %s)" % plant.get("flaw", "") if plant else ""
            self.step(steps, rid, "drafter", summ, draft, "drafted", None, "checker", attempt=attempt, injected=bool(plant), source=src, note=note.strip() or None)

            fails = run_deterministic(checks, rec, draft)
            llm_src = []
            if not fails:
                try:
                    fails, llm_src = run_llm(checks, rec, draft, self.provider, "checker:%s:%d" % (rid, attempt), self.cfg["rules_text"])
                except BudgetExceeded as exc:
                    return self._error(steps, oc, rid, summ, "checker", str(exc))
                except RuntimeError as exc:
                    return self._error(steps, oc, rid, summ, "checker", "LLM check failed: %s" % exc)
            n_rules = sum(1 for c in checks if when_ok(c.get("when"), rec))
            if not fails:
                if oc["first_pass"] is None:
                    oc["first_pass"] = attempt == 1
                oc.update(disposition="ready", final_draft=draft)
                self.step(steps, rid, "checker", summ, "Pass. %d applicable rules checked (deterministic first, then tone review)." % n_rules, "pass", None, "ready", attempt=attempt, source="+".join(["rules"] + llm_src))
                return steps, oc
            if attempt == 1:
                oc["first_pass"] = False
            oc["rule_ids_failed"] += [f["rule_id"] for f in fails]
            self.step(
                steps, rid, "checker", summ,
                "Fail. " + " | ".join("%s: %s" % (f["rule_id"], f["reason"]) for f in fails),
                "fail", fails[0]["rule_id"], "drafter" if attempt == 1 else "risk",
                attempt=attempt, rule_ids=[f["rule_id"] for f in fails], source="+".join(["rules"] + llm_src),
            )
            feedback, prev = fails, draft
        oc.update(disposition="escalated", escalated_by="checker", reason="failed review twice (%s)" % fails[0]["rule_id"])
        self.step(steps, rid, "risk", summ, "Draft failed the checker twice. Routed to a human reviewer instead of a third try.", "escalate", fails[0]["rule_id"], "human", source="rule")
        return steps, oc

    def _error(self, steps, oc, rid, summ, role, msg):
        self.errors.append({"record_id": rid, "role": role, "error": msg})
        oc.update(disposition="escalated", escalated_by="error", reason=msg)
        self.step(steps, rid, role, summ, "Error: %s. Routed to a human." % msg, "error", None, "human")
        return steps, oc

    def execute(self):
        started = now()
        t0 = time.time()
        scored, reasons, intake_src = self.intake()
        n = len(scored)
        queue_step = {
            "pack": self.pack, "record_id": "queue", "role": "intake",
            "input_summary": "%d synthetic records from %s" % (n, os.path.basename(self.data_path)),
            "output": [{"id": r["id"], "score": s, "reason": reasons.get(r["id"], "")} for s, r in scored],
            "verdict": "queued", "rule_id": None, "handoff_to": "risk", "timestamp": now(), "source": intake_src,
        }
        workers = 1 if self.mock else int(os.environ.get("WORKERS", "6"))
        jobs = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for i, (s, r) in enumerate(scored, 1):
                jobs.append(pool.submit(self.process, r, i, n, s, reasons.get(r["id"], ""), intake_src))
            results = [j.result() for j in jobs]
        steps = [queue_step]
        outcomes = []
        for st, oc in results:
            steps += st
            outcomes.append(oc)
        duration = round(time.time() - t0, 2)
        ledger_total = self.provider.commit_ledger(self.pack, started)
        self.provider.save_recordings(started)
        card = self.scorecard(outcomes, steps, started, duration, ledger_total)
        report = {
            "pack": self.pack, "record_id": "run", "role": "reporter",
            "input_summary": "%d steps, %d records" % (len(steps), n),
            "output": "Ready %d, escalated %d (%d no-contact), checker catches %d, errors %d." % (
                card["ready"], card["escalated"], card["no_contact"], card["checker_catches"], card["errors"]),
            "verdict": "reported", "rule_id": None, "handoff_to": None, "timestamp": now(), "source": "engine",
        }
        steps.append(report)
        for i, s in enumerate(steps, 1):
            s["id"] = i
        card["steps"] = len(steps)
        run = {
            "schema": "agent-ops-kit/run@1",
            "pack": self.pack,
            "title": self.cfg["roles"].get("title", self.pack),
            "role_labels": {k: self.cfg["roles"][k].get("label", k) for k in ROLE_ORDER if k in self.cfg["roles"]},
            "started_at": started,
            "mode": card["mode"],
            "model": card["model"],
            "rules": [{"id": c["id"], "type": c["type"], "title": c.get("title", "")} for c in self.cfg["checks"]],
            "triggers": [{"id": t["id"], "reason": t["reason"], "no_contact": bool(t.get("no_contact"))} for t in self.cfg["esc"].get("triggers", [])],
            "steps": steps,
            "records": outcomes,
            "errors": self.errors,
        }
        os.makedirs(self.out_dir, exist_ok=True)
        with open(os.path.join(self.out_dir, "run.json"), "w", encoding="utf-8") as fh:
            json.dump(run, fh, indent=1)
        with open(os.path.join(self.out_dir, "scorecard.json"), "w", encoding="utf-8") as fh:
            json.dump(card, fh, indent=1)
        with open(os.path.join(self.out_dir, "scorecard.md"), "w", encoding="utf-8") as fh:
            fh.write(scorecard_md(card))
        return run, card

    def scorecard(self, outcomes, steps, started, duration, ledger_total):
        p = self.provider
        drafted = [o for o in outcomes if o["attempts"] > 0]
        fp = sum(1 for o in drafted if o["first_pass"])
        if not self.mock:
            mode = "live"
        elif p.replayed and not p.templated:
            mode = "mock-replay"
        elif p.replayed:
            mode = "mock-mixed"
        else:
            mode = "mock-template"
        card = {
            "pack": self.pack,
            "mode": mode,
            "model": p.model if not self.mock else (p.recorded_model or "none (offline templates)"),
            "started_at": started,
            "records": len(outcomes),
            "ready": sum(1 for o in outcomes if o["disposition"] == "ready"),
            "escalated": sum(1 for o in outcomes if o["disposition"] == "escalated"),
            "escalated_by_rule": sum(1 for o in outcomes if o["escalated_by"] == "risk:rule"),
            "escalated_by_judgment": sum(1 for o in outcomes if o["escalated_by"] == "risk:judgment"),
            "escalated_by_checker": sum(1 for o in outcomes if o["escalated_by"] == "checker"),
            "no_contact": sum(1 for o in outcomes if o["no_contact"]),
            "drafts_written": sum(1 for s in steps if s["role"] == "drafter"),
            "planted_flaws_injected": sum(1 for o in outcomes if o["injected"]),
            "first_pass_pass": fp,
            "first_pass_rate": round(fp / len(drafted), 3) if drafted else 0.0,
            "checker_catches": sum(1 for s in steps if s["role"] == "checker" and s["verdict"] == "fail"),
            "revisions": sum(1 for s in steps if s["role"] == "drafter" and s.get("attempt") == 2),
            "fixed_on_retry": sum(1 for o in outcomes if o["disposition"] == "ready" and o["attempts"] == 2),
            "errors": len(self.errors),
            "llm_calls": p.calls,
            "replayed_calls": p.replayed,
            "template_calls": p.templated,
            "tokens_in": p.tokens_in,
            "tokens_out": p.tokens_out,
            "cost_usd": round(p.cost, 4),
            "spend_total_usd": round(ledger_total, 4),
            "spend_cap_usd": p.cap,
            "duration_s": duration,
        }
        return card


LABELS = [
    ("records", "Records in queue"),
    ("ready", "Ready drafts (not sent)"),
    ("escalated", "Escalated to a human"),
    ("escalated_by_rule", "  by hard trigger"),
    ("escalated_by_judgment", "  by model judgment"),
    ("escalated_by_checker", "  after failing review twice"),
    ("no_contact", "No-contact records (cease, attorney, do-not-contact)"),
    ("drafts_written", "Drafts written (incl. retries)"),
    ("planted_flaws_injected", "Planted flawed drafts"),
    ("first_pass_pass", "Passed review on first try"),
    ("first_pass_rate", "First-pass rate"),
    ("checker_catches", "Checker catches"),
    ("revisions", "Revisions"),
    ("fixed_on_retry", "Fixed on retry"),
    ("errors", "Errors"),
    ("llm_calls", "Live model calls"),
    ("replayed_calls", "Replayed calls"),
    ("template_calls", "Template calls"),
    ("tokens_in", "Tokens in"),
    ("tokens_out", "Tokens out"),
    ("cost_usd", "Cost this run (USD)"),
    ("spend_total_usd", "Total live spend, all runs (USD)"),
    ("spend_cap_usd", "Spend cap (USD)"),
    ("duration_s", "Wall time (s)"),
]


def scorecard_md(card):
    out = [
        "# Scorecard: %s" % card["pack"],
        "",
        "Mode: **%s** · Model: %s · Started: %s" % (card["mode"], card["model"], card["started_at"]),
        "",
        "Synthetic data only. Drafts are never sent. Not legal advice.",
        "",
        "| Metric | Key | Value |",
        "| --- | --- | --- |",
    ]
    for key, label in LABELS:
        val = card[key]
        if isinstance(val, float) and val.is_integer() and key != "first_pass_rate":
            val = int(val)  # print 5.0 as 5, the way the replay page shows it
        if key == "first_pass_rate":
            val = "%.1f%%" % (val * 100)
        out.append("| %s | %s | %s |" % (label.strip(), key, val))
    return "\n".join(out) + "\n"

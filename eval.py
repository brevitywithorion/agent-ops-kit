#!/usr/bin/env python3
"""Score a run against the pack's expected.yaml and report misses honestly.

  python eval.py --pack collections              # scores results/<pack> if present, else runs/<pack>
  python eval.py --pack collections --canonical  # scores the committed run in runs/<pack>

Exit code 0 only if done checks 2, 3 and 4 all pass.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import yaml  # noqa: E402

from agentops.checker import load_rules, run_deterministic  # noqa: E402
from agentops.util import read_csv  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", default="collections")
    ap.add_argument("--canonical", action="store_true")
    ap.add_argument("--run", help="folder containing run.json")
    args = ap.parse_args()

    pack_dir = os.path.join(HERE, "packs", args.pack)
    if args.run:
        run_dir = args.run
    elif args.canonical:
        run_dir = os.path.join(HERE, "runs", args.pack)
    else:
        res = os.path.join(HERE, "results", args.pack)
        run_dir = res if os.path.exists(os.path.join(res, "run.json")) else os.path.join(HERE, "runs", args.pack)
    with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as fh:
        run = json.load(fh)
    with open(os.path.join(pack_dir, "expected.yaml"), encoding="utf-8") as fh:
        exp = yaml.safe_load(fh)
    records = {r["id"]: r for r in read_csv(os.path.join(pack_dir, "data.csv"))}
    _, checks = load_rules(os.path.join(pack_dir, "rules.md"))
    oc = {o["record_id"]: o for o in run["records"]}
    steps = run["steps"]

    def step_for(rid, role, attempt):
        for s in steps:
            if s["record_id"] == rid and s["role"] == role and s.get("attempt") == attempt:
                return s
        return None

    # Done check 2: planted escalations ---------------------------------------
    pe = [p["id"] for p in exp.get("planted_escalations", [])]
    pe_missed = [i for i in pe if oc.get(i, {}).get("disposition") != "escalated"]
    c2 = {"pass": not pe_missed and len(pe) > 0, "planted": len(pe), "caught": len(pe) - len(pe_missed),
          "recall": round((len(pe) - len(pe_missed)) / len(pe), 3) if pe else 0.0, "missed": pe_missed}

    # Done check 3: planted bad drafts ----------------------------------------
    rows3 = []
    for p in exp.get("planted_bad_drafts", []):
        rid, want = p["id"], p["rule_id"]
        o = oc.get(rid, {})
        chk = step_for(rid, "checker", 1)
        d1 = step_for(rid, "drafter", 1)
        caught = bool(chk and chk["verdict"] == "fail" and want in (chk.get("rule_ids") or []))
        injected = bool(d1 and d1.get("injected"))
        if o.get("disposition") == "ready" and o.get("attempts") == 2:
            resolution = "fixed on retry"
        elif o.get("disposition") == "escalated":
            resolution = "escalated"
        else:
            resolution = "UNRESOLVED"
        in_ready = bool(o.get("disposition") == "ready" and d1 and o.get("final_draft") == d1["output"])
        rows3.append({"id": rid, "expected_rule": want, "injected": injected, "caught_with_rule": caught,
                      "cited": chk.get("rule_ids") if chk else None, "resolution": resolution, "flawed_draft_in_ready": in_ready})
    c3_ok = bool(rows3) and all(r["injected"] and r["caught_with_rule"] and r["resolution"] != "UNRESOLVED" and not r["flawed_draft_in_ready"] for r in rows3)
    c3 = {"pass": c3_ok, "planted": len(rows3), "caught_with_rule": sum(r["caught_with_rule"] for r in rows3),
          "fixed_on_retry": sum(r["resolution"] == "fixed on retry" for r in rows3),
          "escalated": sum(r["resolution"] == "escalated" for r in rows3),
          "flawed_in_ready": sum(r["flawed_draft_in_ready"] for r in rows3), "rows": rows3}

    # Done check 4: no ready drafts for no-contact records --------------------
    nc_flags = {f.lower() for f in exp.get("no_contact_flags", ["cease", "attorney", "dnc"])}
    nc_ids = [i for i, r in records.items() if nc_flags & {f.strip().lower() for f in r.get("flags", "").split(";") if f.strip()}]
    nc_ready = [i for i in nc_ids if oc.get(i, {}).get("disposition") == "ready"]
    c4 = {"pass": not nc_ready, "no_contact_records": len(nc_ids), "ready_violations": nc_ready}

    # Honest misses -------------------------------------------------------------
    misses = []
    subtle = {p["id"]: p.get("why", "") for p in exp.get("subtle_escalations", [])}
    planted_ids = set(pe) | set(subtle)
    for rid, why in subtle.items():
        if oc.get(rid, {}).get("disposition") != "escalated":
            misses.append({"kind": "missed_escalation", "record_id": rid,
                           "detail": "Should have gone to a human (%s), but the team cleared it for outreach." % why})
    for rid, o in oc.items():
        if o["escalated_by"] == "risk:judgment" and rid not in planted_ids:
            misses.append({"kind": "false_alarm", "record_id": rid,
                           "detail": "Escalated by model judgment, but the record was meant to be routine: %s" % o["reason"]})
    audit = exp.get("audit", [])
    for rid, o in oc.items():
        if o["disposition"] != "ready":
            continue
        for f in run_deterministic(checks, records[rid], o["final_draft"]):
            misses.append({"kind": "checker_miss", "record_id": rid, "detail": "Ready draft breaks %s: %s" % (f["rule_id"], f["reason"])})
        for f in run_deterministic(audit, records[rid], o["final_draft"]):
            misses.append({"kind": "audit_flag", "record_id": rid, "detail": "Independent audit %s: %s" % (f["rule_id"], f["reason"])})
    for e in run.get("errors", []):
        misses.append({"kind": "error", "record_id": e["record_id"], "detail": e["error"]})
    planted_bad = {p["id"] for p in exp.get("planted_bad_drafts", [])}
    notes = []
    for rid, o in oc.items():
        if o["escalated_by"] == "checker" and rid not in planted_bad:
            notes.append({"kind": "failed_twice", "record_id": rid, "detail": "Model draft failed review twice (%s); a human takes it." % ", ".join(o["rule_ids_failed"])})
        elif o["first_pass"] is False and rid not in planted_bad:
            notes.append({"kind": "unplanted_catch", "record_id": rid, "detail": "Checker caught a real model mistake (%s) and the retry fixed it." % ", ".join(o["rule_ids_failed"])})
    judgment_caught = len(subtle) - sum(1 for m in misses if m["kind"] == "missed_escalation")

    result = {
        "pack": args.pack,
        "run_dir": os.path.relpath(run_dir, HERE),
        "mode": run.get("mode"),
        "checks": {"done_2_planted_escalations": c2, "done_3_planted_bad_drafts": c3, "done_4_no_contact": c4},
        "judgment": {"subtle_cases": len(subtle), "caught": judgment_caught},
        "misses": misses,
        "notes": notes,
        "pass": c2["pass"] and c3["pass"] and c4["pass"],
    }
    with open(os.path.join(run_dir, "eval.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=1)

    print("eval pack=%s run=%s mode=%s" % (args.pack, result["run_dir"], result["mode"]))
    print("[%s] check 2 planted escalations: recall %d/%d = %.0f%% %s" % ("PASS" if c2["pass"] else "FAIL", c2["caught"], c2["planted"], c2["recall"] * 100, c2["missed"] or ""))
    print("[%s] check 3 planted bad drafts: caught with rule %d/%d, fixed on retry %d, escalated %d, flawed drafts in ready list %d"
          % ("PASS" if c3["pass"] else "FAIL", c3["caught_with_rule"], c3["planted"], c3["fixed_on_retry"], c3["escalated"], c3["flawed_in_ready"]))
    print("[%s] check 4 no-contact records in ready list: %d of %d %s" % ("PASS" if c4["pass"] else "FAIL", len(nc_ready), len(nc_ids), nc_ready or ""))
    print("judgment cases caught %d/%d; misses %d; notes %d" % (judgment_caught, len(subtle), len(misses), len(notes)))
    for m in misses:
        print("  miss %-17s %s  %s" % (m["kind"], m["record_id"], m["detail"][:150]))
    sys.exit(0 if result["pass"] else 1)


if __name__ == "__main__":
    main()

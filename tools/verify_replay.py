#!/usr/bin/env python3
"""Check that an offline replay matches the committed run.

  MOCK=1 python run.py --pack collections
  python tools/verify_replay.py --pack collections

Compares results/<pack>/run.json with runs/<pack>/run.json record by record:
disposition, who escalated it, attempts, rule ids failed and the final draft.
Exit code 0 only if every record matches.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIELDS = ("disposition", "escalated_by", "attempts", "rule_ids_failed", "first_pass", "final_draft")


def load(path):
    with open(path, encoding="utf-8") as fh:
        return {r["record_id"]: r for r in json.load(fh)["records"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", default="collections")
    args = ap.parse_args()
    committed = load(os.path.join(HERE, "runs", args.pack, "run.json"))
    replay = load(os.path.join(HERE, "results", args.pack, "run.json"))
    diffs = []
    for rid in sorted(set(committed) | set(replay)):
        a, b = committed.get(rid), replay.get(rid)
        if a is None or b is None:
            diffs.append("%s: only in %s" % (rid, "replay" if a is None else "committed run"))
            continue
        for f in FIELDS:
            if a.get(f) != b.get(f):
                diffs.append("%s: %s differs" % (rid, f))
    status = "MATCH" if not diffs else "DIFF"
    print("verify pack=%s records=%d %s (%d differences)" % (args.pack, len(committed), status, len(diffs)))
    for d in diffs[:20]:
        print("  " + d)
    sys.exit(0 if not diffs else 1)


if __name__ == "__main__":
    main()

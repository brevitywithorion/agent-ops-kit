#!/usr/bin/env python3
"""Run one scenario pack through the agent team.

  MOCK=1 python run.py --pack collections         # offline, free
  python run.py --pack support                    # live, needs MODEL_* env vars
  python run.py --pack sales --data my.csv        # your own data, same columns
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from agentops.engine import Run  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="Agent Ops Kit runner")
    ap.add_argument("--pack", default="collections", help="folder name under packs/ (default: collections)")
    ap.add_argument("--data", help="CSV to use instead of the pack's data.csv")
    ap.add_argument("--out", help="output folder (default: results/<pack>)")
    ap.add_argument("--canonical", action="store_true", help="write to runs/<pack> (the committed run the replay page reads)")
    args = ap.parse_args()

    mock = os.environ.get("MOCK", "") == "1"
    pack_dir = os.path.join(HERE, "packs", args.pack)
    if not os.path.isdir(pack_dir):
        names = sorted(d for d in os.listdir(os.path.join(HERE, "packs")) if not d.startswith("_"))
        sys.exit("unknown pack %r; available: %s" % (args.pack, ", ".join(names)))
    data = args.data or os.path.join(pack_dir, "data.csv")
    canonical_dir = os.path.join(HERE, "runs", args.pack)
    out = args.out or (canonical_dir if args.canonical else os.path.join(HERE, "results", args.pack))

    run, card = Run(args.pack, pack_dir, data, out, mock, canonical_dir).execute()
    print("pack=%s mode=%s model=%s" % (card["pack"], card["mode"], card["model"]))
    print(
        "records=%d ready=%d escalated=%d no_contact=%d checker_catches=%d fixed_on_retry=%d errors=%d"
        % (card["records"], card["ready"], card["escalated"], card["no_contact"], card["checker_catches"], card["fixed_on_retry"], card["errors"])
    )
    print("cost_usd=%.4f spend_total_usd=%.4f cap_usd=%.2f time=%.1fs" % (card["cost_usd"], card["spend_total_usd"], card["spend_cap_usd"], card["duration_s"]))
    print("wrote %s/run.json and %s/scorecard.md" % (os.path.relpath(out, HERE), os.path.relpath(out, HERE)))


if __name__ == "__main__":
    main()

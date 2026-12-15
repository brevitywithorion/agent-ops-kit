"""Tests for eval.py scoring, run against copies of the committed runs."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from agentops.util import read_csv  # noqa: E402


def run_eval(pack, run_dir):
    proc = subprocess.run([sys.executable, os.path.join(ROOT, "eval.py"), "--pack", pack, "--run", run_dir],
                          capture_output=True, text=True)
    with open(os.path.join(run_dir, "eval.json"), encoding="utf-8") as fh:
        return proc.returncode, json.load(fh)


class EvalScoring(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def copy_run(self, pack):
        dst = os.path.join(self.tmp, pack)
        os.makedirs(dst)
        shutil.copy(os.path.join(ROOT, "runs", pack, "run.json"), dst)
        return dst

    def edit_run(self, run_dir, fn):
        path = os.path.join(run_dir, "run.json")
        with open(path, encoding="utf-8") as fh:
            run = json.load(fh)
        fn(run)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(run, fh)

    def test_committed_runs_pass_all_checks(self):
        for pack in ("collections", "support", "sales"):
            code, result = run_eval(pack, self.copy_run(pack))
            self.assertEqual(code, 0, pack)
            self.assertTrue(result["pass"], pack)
            self.assertEqual(result["checks"]["done_2_planted_escalations"]["recall"], 1.0, pack)

    def test_no_contact_record_marked_ready_fails_check_4(self):
        pack = "collections"
        records = read_csv(os.path.join(ROOT, "packs", pack, "data.csv"))
        nc = next(r["id"] for r in records if {"cease", "attorney", "dnc"} & {f.strip() for f in r["flags"].split(";")})
        run_dir = self.copy_run(pack)

        def mark_ready(run):
            for r in run["records"]:
                if r["record_id"] == nc:
                    r["disposition"] = "ready"
                    r["final_draft"] = {"subject": "s", "body": "b", "send_time_local": "10:00"}
        self.edit_run(run_dir, mark_ready)
        code, result = run_eval(pack, run_dir)
        self.assertEqual(code, 1)
        self.assertIn(nc, result["checks"]["done_4_no_contact"]["ready_violations"])

    def test_missed_planted_escalation_lowers_recall(self):
        pack = "support"
        with open(os.path.join(ROOT, "packs", pack, "expected.yaml"), encoding="utf-8") as fh:
            target = yaml.safe_load(fh)["planted_escalations"][0]["id"]
        run_dir = self.copy_run(pack)

        def clear(run):
            for r in run["records"]:
                if r["record_id"] == target:
                    r["disposition"] = "skipped"
        self.edit_run(run_dir, clear)
        code, result = run_eval(pack, run_dir)
        c2 = result["checks"]["done_2_planted_escalations"]
        self.assertEqual(code, 1)
        self.assertIn(target, c2["missed"])
        self.assertLess(c2["recall"], 1.0)


if __name__ == "__main__":
    unittest.main()

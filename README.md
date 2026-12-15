# Agent Ops Kit

A small, forkable **agent team with guardrails**. One engine runs five roles over a business queue: prioritize, screen for risk, draft, check against a written rulebook, and report. Scenarios are swappable folders, so the same team and the same guardrails handle collections follow-up, support ticket triage and sales lead qualification without engine changes.

Replay page: https://orionwills.com/agent-ops-kit/

> **Synthetic data, not legal advice.** Every person, company and account in this repo is invented. Nothing is ever sent: ready drafts only land in a list. The rulebooks are demo checklists built on plain-language summaries of public rules (FDCPA/Reg F, a sample support policy, CAN-SPAM). Passing them does not make a message compliant.

## What it does

| Role | Job |
| --- | --- |
| Intake / Prioritizer | Scores the queue with a plain formula from `roles.yaml`, then a model writes a one-line reason per record. |
| Risk Flagger / Escalation | Before any drafting: hard triggers from `escalation.yaml` (cease, attorney, safety, competitor...), then a model reads the notes for cases keywords miss. Risky records go to a human queue. |
| Drafter | Writes the first-touch message as JSON (subject, body, planned local send time). |
| Checker | Deterministic rules from `rules.md` first (contact hours, required and banned language, amounts, flags), then a model tone review. Every fail cites a rule id. One retry, then a human. |
| Run Reporter | Writes `run.json` (every step and handoff) and `scorecard.md`. |

`eval.py` then grades the run against `expected.yaml`, an answer key the agents never see: planted escalations, planted bad drafts (deliberately broken first drafts from `plants.yaml`, so the checker demo is reliable), subtle cases only judgment can catch, and independent audit checks. It lists every miss instead of hiding it.

## Run it yourself in 60 seconds

Offline and free: no API key, no network after install. Needs Python 3 (tested on 3.13) and PyYAML.

```bash
git clone https://github.com/brevitywithorion/agent-ops-kit.git
cd agent-ops-kit
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
MOCK=1 python run.py --pack collections
python eval.py --pack collections
python tools/verify_replay.py --pack collections
```

Expected output (the cost and time lines are always zero in offline mode):

```text
pack=collections mode=mock-replay model=gemini-3.5-flash-lite
records=50 ready=38 escalated=12 no_contact=3 checker_catches=10 fixed_on_retry=10 errors=0
eval pack=collections run=results/collections mode=mock-replay
[PASS] check 2 planted escalations: recall 8/8 = 100%
[PASS] check 3 planted bad drafts: caught with rule 7/7, fixed on retry 7, escalated 0, flawed drafts in ready list 0
[PASS] check 4 no-contact records in ready list: 0 of 3
judgment cases caught 4/4; misses 3; notes 3
verify pack=collections records=50 MATCH (0 differences)
```

The other two packs:

```text
support:  records=30 ready=20 escalated=10 no_contact=1 checker_catches=14 fixed_on_retry=8 errors=0
          judgment cases caught 3/3; misses 0; notes 6
sales:    records=30 ready=26 escalated=4 no_contact=1 checker_catches=5 fixed_on_retry=5 errors=0
          judgment cases caught 0/2; misses 2; notes 0   (offline templates, see Limits)
```

`MOCK=1` never touches the network. It replays the recorded live run in `runs/<pack>/recordings.json` when the prompts match, and otherwise falls back to the templates in `roles.yaml`. Output goes to `results/<pack>/` (`run.json`, `scorecard.md`, `scorecard.json`, and `eval.json` after eval). `tools/verify_replay.py` compares your replay with the committed run record by record (disposition, who escalated, attempts, failed rule ids, final draft).

Run the unit tests (standard library only):

```bash
python -m unittest discover -s tests -v
```

## Live mode

Any OpenAI-compatible chat API works. Set these in your shell (see `.env.example`; never commit keys):

```bash
export MODEL_BASE_URL=https://api.openai.com/v1
export MODEL_NAME=gpt-4o-mini
export MODEL_API_KEY=...            # your key
export MODEL_PRICE_IN_PER_M=0.15    # your model's price per 1M input tokens
export MODEL_PRICE_OUT_PER_M=0.60   # and output tokens
export MAX_SPEND_USD=5              # hard cap across all live runs
python run.py --pack support
```

Every live call is checked against `runs/spend_ledger.json` first, and its cost is written to the ledger right after the call (file lock, atomic replace), so the cap holds across runs, parallel runs and a run that is killed. Live mode needs an https `MODEL_BASE_URL` (plain http only for localhost) and never follows redirects, so the key goes only to the host you set. On free tiers with low request limits, set `WORKERS=1` and `MODEL_MIN_INTERVAL_S=4.5`. `--canonical` writes into `runs/<pack>/` (what the replay page reads) and saves fresh recordings. Cost is an estimate from token counts and the prices you set.

## Use your own data

```bash
MOCK=1 python run.py --pack collections --data path/to/your.csv
```

Keep the pack's column names (see `SCHEMA.md`). Common columns are `id, name, timezone, channel, flags, notes`.

## Add a scenario pack

A pack is one folder under `packs/`. Copy an existing one and edit:

1. `data.csv`: your records (columns in `SCHEMA.md`).
2. `roles.yaml`: role labels, intake scoring, prompts, and an offline `mock` template for the drafter.
3. `rules.md`: a readable rule table plus one fenced `yaml` block with `checks:`. Deterministic types: `flag_block`, `required_phrase`, `banned_phrase`, `regex_banned`, `hours`, `amount_match`, `max_len`. Model-judged: `llm`.
4. `escalation.yaml`: hard `triggers` (first match wins, `no_contact: true` blocks all outreach) and an optional `judgment_prompt`.
5. `expected.yaml` (for eval) and optionally `plants.yaml` (deliberately flawed first drafts).

Then `MOCK=1 python run.py --pack <name>` and `python eval.py --pack <name>`. No engine code changes.

To regenerate the bundled synthetic data: `python tools/generate_data.py` (seeded, identical output every time).

## What's in the box

```
run.py / eval.py        CLI
agentops/engine.py      the five-role pipeline (pack-agnostic)
agentops/checker.py     deterministic-first checker
agentops/provider.py    OpenAI-compatible client, MOCK replay, spend cap
packs/<name>/           data.csv, roles.yaml, rules.md, escalation.yaml, expected.yaml, plants.yaml
runs/<name>/            committed canonical run: run.json, scorecard.md/json, eval.json, recordings.json
runs/spend_ledger.json  every live run's tokens and estimated cost
SCHEMA.md               every input and output format
tests/                  unit tests for checker rules and eval scoring
tools/                  synthetic data generator, replay verifier
```

## Design decisions and trade-offs

- **Deterministic rules before model review.** Contact hours, banned and required language, amounts and no-contact flags are plain code. The model tone review only runs once those pass. Cheap, certain checks never depend on a model, and every fail cites a rule id. The trade-off: phrase rules are blunt (see Limits).
- **Escalation triggers before any drafting.** Keyword triggers (cease, attorney, safety and so on) run before a model sees the record, then a model reads the notes for cases keywords miss. Risky records go to a human queue, not to the drafter.
- **One retry, then a human.** A failed draft gets one rewrite with the cited rules. If it fails again, it goes to a person. More retries would raise the pass rate but hide drafts the model cannot get right.
- **Hard spend cap.** Every live call checks `runs/spend_ledger.json` first and records its cost right after, so the cap holds across runs, parallel workers and killed runs.
- **Grading against an answer key the agents never see.** `eval.py` reads `expected.yaml`, which no prompt includes. It lists misses and false alarms instead of only a pass count.
- **What would change for production:** real rulebooks owned by compliance, timezone-aware scheduling, a sender with opt-out handling, a review UI for the human queue, logging and alerting, more than one run per scenario to measure variance, and evals on real (consented, redacted) records instead of synthetic ones.

## Runs

Six live runs were made, all with `gemini-3.5-flash-lite` on 2026-12-14 (UTC). Total estimated spend: **$0.1466 of a $5.00 cap** (from `runs/spend_ledger.json`).

| # | Pack | Started (UTC) | Calls | Est. cost | Shown? |
| --- | --- | --- | --- | --- | --- |
| 1 | collections | 20:41 | 81 | $0.0259 | No. Outputs were not saved (missing folder bug); spend counted. |
| 2 | collections | 20:44 | 79 | $0.0260 | No. Hit HTTP 429 rate limits on many calls; replaced by run 5. |
| 3 | support | 20:46 | 54 | $0.0160 | No. Hit HTTP 429 rate limits on many calls; replaced by run 6. |
| 4 | sales | 20:48 | 50 | $0.0156 | No. Hit HTTP 429 rate limits on many calls; set aside. |
| 5 | collections | 20:51 | 122 | $0.0402 | **Yes**, committed in `runs/collections/`. |
| 6 | support | 21:02 | 84 | $0.0230 | **Yes**, committed in `runs/support/`. |

A throttled sales rerun was started after run 6 but the free-tier daily quota ran out partway. That older code saved spend only at the end of a run, so its few cents are not in the ledger. The committed sales run (`runs/sales/`) is an offline template run with no model calls.

## Limits (read these)

- **The planted flaws are self-designed smoke tests.** I wrote the planted bad drafts, the rules that catch them and the grader. A perfect score on planted cases shows the wiring works. It does not measure how well a model would do on real work. The more useful numbers are the first-pass rates (73.7% collections, 52.2% support), the judgment cases and the listed misses.
- **Sales shows no model judgment.** The committed sales run is offline templates, so its judgment pass catches 0 of 2 subtle cases and its first-pass rate (80.8%) comes from planted flaws only, not model drafts.
- **One run per scenario.** Model output varies between runs. These are single runs, not averages.
- **Demo rulebooks, not compliance.** Rules are simplified summaries with sources cited in each `rules.md`. Real compliance needs counsel and far more rules (validation notice contents, call frequency caps, state laws, opt-out handling across channels).
- **Planted cases are planted.** The bad first drafts in `plants.yaml` are injected on purpose. They prove the checker fires, not that a model would make those exact mistakes. Unplanted misses are what `eval.py` lists under misses.
- **The model can be wrong.** The tone review and the judgment pass are model calls. They can miss things or raise false alarms, and the recorded runs show both.
- **Records are untrusted input.** Notes and messages go into model prompts, so a hostile note could try to steer the model. The deterministic rules and flags still apply to every draft, and escalation triggers run before any model sees the record, but the model-judged parts (judgment pass, tone review) can be fooled.
- **Packs are code-equivalent.** Rules can contain regexes (a bad one can hang a run) and pack text becomes prompt text. Templates only substitute plain {name} fields. Only run packs you trust.
- **The contact-hours rule checks the time the draft states.** It does not compare it with the record's timezone column, and nothing here schedules or sends. If you add a sender, convert and check the time there.
- **Opt-outs are keyword rules plus a model.** Plain-words opt-outs are caught by phrase lists in each pack's `escalation.yaml`; other wording relies on the model judgment. Add your own phrases and flags before using real records.
- **Amount check is a pattern.** It compares dollar-sign amounts, two-decimal numbers and numbers followed by dollars or USD with the record. Amounts written in words are not checked, and a date written like 12.14 would be read as an amount (the draft is then retried and, if it still fails, goes to a human).
- **Phrase rules are blunt.** Required and banned phrase checks are substring matches. They catch the obvious and miss paraphrases, and they can flag harmless wording.
- **Synthetic, small data.** 30 to 50 records per scenario. No real people, no real sends, no integrations.
- **Spend is an estimate.** It uses token counts from the API and the per-token prices you configure. Your provider's bill is the source of truth.

## License

MIT. See `LICENSE`.

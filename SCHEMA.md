# Schemas

Everything the engine reads and writes. Defined before the replay page was built; the page reads only these files.

## Pack folder: `packs/<name>/`

| File | Required | Purpose |
| --- | --- | --- |
| `data.csv` | yes | One row per record (account, ticket, lead). |
| `roles.yaml` | yes | Labels, prompts, intake scoring and offline templates for the five roles. |
| `rules.md` | yes | Human-readable rulebook plus one fenced `yaml` block with `checks:` for the checker. |
| `escalation.yaml` | yes | Hard escalation triggers and the judgment prompt. |
| `expected.yaml` | for eval | Planted escalations, planted bad drafts, subtle cases and audit checks. |
| `plants.yaml` | optional | Deliberately flawed first drafts, swapped in so the checker demo is reliable. |

### data.csv columns

Common to every pack (the engine relies on these):

| Column | Type | Notes |
| --- | --- | --- |
| `id` | string | Unique, e.g. `C-001`. |
| `name` | string | Synthetic. Templates get `{first}` (first word) for free. |
| `timezone` | IANA zone | Used by the contact-hours rule (send time is planned in local time). |
| `channel` | `email` / `sms` / `chat` | Rules can depend on it. |
| `flags` | `;`-separated | Vocabulary includes `cease`, `attorney`, `dnc` (no contact) plus pack flags such as `hardship`, `dispute`, `existing_customer`. |
| `notes` | free text | Read by keyword triggers and by the model's judgment pass. |

Pack-specific columns:

- collections: `contact, creditor, balance, days_past_due, payments_last_6mo, promises_broken, first_contact`
- support: `contact, tier, plan, category, days_since_purchase, order_total, subject, message`
- sales: `title, company, industry, employees, region, contact, source`

Templates and rule phrases can use any column as `{column}`, plus `{first}`, `{balance_fmt}` and `{order_total_fmt}`.

### Condition language (`when`)

Used by rules, triggers, scoring and templates: `{field: X, equals: v}`, `not_equals`, `in: [..]`, `gt`, `lt`, `contains_any: [..]` (substring match, or set match for `flags`). A list of conditions means all must hold.

### rules.md `checks:` entries

| Field | Meaning |
| --- | --- |
| `id` | Rule id the checker cites, e.g. `C-THR-1`. Unique per pack. |
| `type` | `flag_block`, `required_phrase`, `banned_phrase`, `regex_banned`, `hours`, `amount_match`, `max_len` (deterministic) or `llm` (model review). |
| `title` | Short label shown on the page. |
| `when` | Optional condition on the record. |
| type fields | `flags`, `phrases_any`, `phrases`, `pattern` + `label`, `start`/`end` (HH:MM), `record_field`, `max`, `prompt`; `field` picks the draft field (default `body`). |

Deterministic checks always run first. `llm` checks run only if every deterministic check passed.

### escalation.yaml

```yaml
triggers:            # checked in order, first match wins
  - {id: ESC-CEASE, reason: "...", no_contact: true, when: {field: flags, contains_any: [cease]}}
judgment_prompt: >   # optional; a model reads each remaining record and may escalate (rule id ESC-JUDGMENT)
```

### expected.yaml

```yaml
no_contact_flags: [cease, attorney, dnc]
planted_escalations: [{id, why}]        # done check 2: must all be escalated
planted_bad_drafts: [{id, rule_id}]     # done check 3: must be caught citing rule_id, then fixed or escalated
subtle_escalations: [{id, why}]         # judgment cases; misses are reported, not hidden
audit: [ ...checks ]                    # extra checks eval.py runs on every ready draft
```

## Outputs

`python run.py --pack <p>` writes to `results/<p>/`; `--canonical` writes to `runs/<p>/` (the committed run the replay page reads).

### run.json

```json
{
  "schema": "agent-ops-kit/run@1",
  "pack": "collections", "title": "...", "started_at": "ISO-8601 UTC", "mode": "live|mock-replay|mock-template|mock-mixed", "model": "...",
  "role_labels": {"intake": "...", "risk": "...", "drafter": "...", "checker": "...", "reporter": "..."},
  "rules": [{"id", "type", "title"}],
  "triggers": [{"id", "reason", "no_contact"}],
  "steps": [ step, ... ],
  "records": [ outcome, ... ],
  "errors": [{"record_id", "role", "error"}]
}
```

**step** (one per agent action, in queue order):

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | int | 1-based position in the run. |
| `pack` | string | Pack name. |
| `record_id` | string | Record id, or `queue` (intake's ordered queue) / `run` (reporter). |
| `role` | string | `intake`, `risk`, `drafter`, `checker`, `reporter`. |
| `input_summary` | string | Short summary of what the agent saw. |
| `output` | string, object or list | Reason line, draft `{subject, body, send_at_local}`, verdict text, or the queue list. |
| `verdict` | string | `queued`, `clear`, `escalate`, `drafted`, `pass`, `fail`, `error`, `reported`. |
| `rule_id` | string or null | Rule or trigger cited (first one if several). |
| `handoff_to` | string or null | Next role, `ready` (ready list, never sent) or `human`. |
| `timestamp` | ISO-8601 UTC | When the step finished. |
| optional | | `attempt` (1 or 2), `rule_ids` (all failures), `injected` (planted flaw), `note`, `source` (`live`, `replay`, `template`, `planted`, `rule`). |

**outcome** (one per record): `record_id, rank, score, flags, disposition (ready|escalated), escalated_by (risk:rule|risk:judgment|checker|error), reason, no_contact, attempts, first_pass, injected, rule_ids_failed, final_draft`.

### scorecard.json / scorecard.md

Same numbers in two formats. Keys: `pack, mode, model, started_at, records, ready, escalated, escalated_by_rule, escalated_by_judgment, escalated_by_checker, no_contact, drafts_written, planted_flaws_injected, first_pass_pass, first_pass_rate, checker_catches, revisions, fixed_on_retry, errors, llm_calls, replayed_calls, template_calls, tokens_in, tokens_out, cost_usd, spend_total_usd, spend_cap_usd, duration_s, steps`. In the markdown table `first_pass_rate` is shown as a percentage with one decimal.

### eval.json

Written next to the run.json it scored: `checks.done_2_planted_escalations`, `checks.done_3_planted_bad_drafts`, `checks.done_4_no_contact` (each with `pass` and counts), `judgment {subtle_cases, caught}`, `misses [{kind, record_id, detail}]` (kinds: `missed_escalation`, `false_alarm`, `checker_miss`, `audit_flag`, `error`), `notes [{kind, record_id, detail}]` (`unplanted_catch`, `failed_twice`), `pass`.

### runs/spend_ledger.json

Every live run has one entry `{run_id, pack, started_at, model, calls, tokens_in, tokens_out, usd}` that is updated after every call (file lock, atomic replace). `total_usd` is checked against `MAX_SPEND_USD` (default 5, must be a positive number) before every call, so the cap holds across runs. Older entries have no `run_id`.

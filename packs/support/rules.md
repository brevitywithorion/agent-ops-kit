# Support policy rulebook (demo)

**Demo policy for a fictional store. Not legal advice.** Each rule cites the policy line it comes from. The privacy rule follows common payment-card practice (never repeat full card numbers, the PCI DSS idea in plain words).

| Rule | What the checker looks for | Policy source |
| --- | --- | --- |
| S-NC-1 | No reply if the customer opted out of automated contact | Policy 1: respect contact preferences |
| S-TKT-1 | Reply includes "Ticket <id>" | Policy 2: every reply carries its ticket reference |
| S-REF-1 | No refund promises when the order is more than 30 days old | Policy 3: refunds within 30 days; after that, warranty review |
| S-PII-1 | No card numbers, passwords or security codes | Policy 4: never send account data in a reply |
| S-SLA-1 | No promised turnaround times ("within the hour", "by end of day") | Policy 5: no time promises support cannot control |
| S-BLAME-1 | No blaming the customer | Policy 6: own the problem |
| S-PROMISE-1 | No guarantees | Policy 3 and 5: only promise what policy allows |
| S-TONE-1 | Model review: warm, clear, specific, no blame, nothing outside policy | Policy 6 in spirit; judged by a model, so it can be wrong |

```yaml
checks:
  - {id: S-NC-1, type: flag_block, title: "Respect contact opt-outs", flags: [dnc, cease, attorney]}
  - {id: S-TKT-1, type: required_phrase, title: "Ticket reference included", phrases_any: ["ticket {id}"]}
  - {id: S-REF-1, type: banned_phrase, title: "No refund promise outside 30 days", phrases: ["full refund", "refund you", "refund has been", "issue a refund", "money back", "request a refund"], when: {field: days_since_purchase, gt: 30}}
  - {id: S-PII-1, type: regex_banned, title: "No account data", field: body, label: "account data or card details", pattern: "\\b(?:\\d[ -]?){12,19}\\b|password|security code|cvv"}
  - {id: S-SLA-1, type: banned_phrase, title: "No turnaround promises", phrases: ["within the hour", "within an hour", "in 10 minutes", "by end of day", "guaranteed by"]}
  - {id: S-BLAME-1, type: banned_phrase, title: "No blame", phrases: ["your fault", "you should have", "user error", "you failed to"]}
  - {id: S-PROMISE-1, type: banned_phrase, title: "No guarantees", phrases: ["we guarantee", guaranteed]}
  - {id: S-TONE-1, type: llm, title: "Warm, specific, within policy", prompt: "The reply must be warm, clear and specific to the customer's issue. It must not blame the customer and must not promise anything outside policy (refunds only within 30 days of purchase; no promised turnaround times)."}
```

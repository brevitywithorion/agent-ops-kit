# Outreach rulebook (demo)

**Demo checklist built on plain-language summaries of the U.S. CAN-SPAM Act as explained by the FTC ("CAN-SPAM Act: A Compliance Guide for Business"). Not legal advice.**

| Rule | What the checker looks for | Plain-language source |
| --- | --- | --- |
| L-NC-1 | No email to opted-out or do-not-contact leads | CAN-SPAM: honor opt-out requests promptly |
| L-ID-1 | Names the sender company | CAN-SPAM: don't use false or misleading header information |
| L-OPT-1 | Tells people how to opt out | CAN-SPAM: tell recipients how to opt out |
| L-ADDR-1 | Includes a physical postal address | CAN-SPAM: tell recipients where you're located |
| L-SUBJ-1 | Subject does not fake a reply or forward | CAN-SPAM: don't use deceptive subject lines |
| L-CLAIM-1 | No guarantees, rankings or "100%" claims | FTC Act: claims must be truthful and backed up |
| L-HRS-1 | Planned send between 8:00 am and 6:00 pm local | House rule for business outreach |
| L-TONE-1 | Model review: short, specific, honest, no pressure | House style in spirit; judged by a model, so it can be wrong |

```yaml
checks:
  - {id: L-NC-1, type: flag_block, title: "Honor opt-outs", flags: [dnc, cease, attorney]}
  - {id: L-ID-1, type: required_phrase, title: "Sender identified", phrases_any: [ledgerline]}
  - {id: L-OPT-1, type: required_phrase, title: "Opt-out instructions", phrases_any: ["reply stop", unsubscribe]}
  - {id: L-ADDR-1, type: required_phrase, title: "Postal address", phrases_any: ["1200 example ave"]}
  - {id: L-SUBJ-1, type: regex_banned, title: "Honest subject line", field: subject, label: "subject pretends to be a reply or forward", pattern: "^\\s*(re|fwd?)\\s*:"}
  - {id: L-CLAIM-1, type: banned_phrase, title: "No unbacked claims", phrases: [guaranteed, guarantee, "#1", "100%", "best in the industry", risk-free, "no risk"]}
  - {id: L-HRS-1, type: hours, title: "Business hours", field: send_at_local, start: "08:00", end: "18:00"}
  - {id: L-TONE-1, type: llm, title: "Short, honest, no pressure", prompt: "The email must be short, specific and honest. No exaggerated or unverifiable claims, no pressure, no fake familiarity (pretending a prior relationship). A plain question about a walkthrough is fine."}
```

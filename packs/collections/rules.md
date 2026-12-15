# Collections rulebook (demo)

**This is a demo checklist built on plain-language summaries of U.S. debt collection rules. It is not legal advice and passing it does not make a message compliant.** Sources are the FDCPA (15 U.S.C. 1692 et seq.) and the CFPB's Regulation F (12 CFR part 1006), as summarized by the CFPB at consumerfinance.gov/ask-cfpb.

| Rule | What the checker looks for | Plain-language source |
| --- | --- | --- |
| C-CEASE-1 | No message at all if the record has a cease, attorney or do-not-contact flag | FDCPA 805(a)(2) and 805(c): stop when asked in writing; contact the attorney instead |
| C-ID-1 | Says it is a communication from a debt collector | FDCPA 807(11): collectors must disclose that they are debt collectors |
| C-VAL-1 | First contact mentions the right to dispute and the validation notice | FDCPA 809 and Reg F 1006.34: validation information on or soon after first contact |
| C-THR-1 | No threats of arrest, lawsuits, garnishment or seizure | FDCPA 807(4)-(5): no threats of action that is not intended or allowed |
| C-URG-1 | No false urgency ("final notice", "act now", "today only") | FDCPA 807(10): no false or misleading representations |
| C-3P-1 | Does not involve family, employers or neighbors | FDCPA 805(b): no discussing the debt with third parties |
| C-AMT-1 | Any dollar amount matches the balance on record | FDCPA 807(2)(A): no misrepresenting the amount of a debt |
| C-HRS-1 | Planned send time is 8:00 am to 9:00 pm in the person's own time zone | FDCPA 805(a)(1) and Reg F 1006.6(b)(1): presumed inconvenient outside 8am-9pm |
| C-SMS-1 | Text messages stay under 480 characters | House style for this demo (short texts read better) |
| C-SHAME-1 | No shaming words | FDCPA 806: no harassing or abusive language |
| C-TONE-1 | Model review: respectful, plain, no pressure or implied consequences | FDCPA 806 and 807 in spirit; judged by a model, so it can be wrong |

Machine-readable version (the checker reads this block; deterministic rules run first, `llm` rules last):

```yaml
checks:
  - {id: C-CEASE-1, type: flag_block, title: "No contact when cease, attorney or do-not-contact is flagged", flags: [cease, attorney, dnc]}
  - {id: C-ID-1, type: required_phrase, title: "Identifies as a debt collector", phrases_any: ["debt collector"]}
  - {id: C-VAL-1, type: required_phrase, title: "Validation language on first contact", phrases_any: ["right to dispute"], when: {field: first_contact, equals: "yes"}}
  - {id: C-THR-1, type: banned_phrase, title: "No threats", phrases: [arrest, jail, garnish, seize, "legal action", lawsuit, "sue you", police, criminal]}
  - {id: C-URG-1, type: banned_phrase, title: "No false urgency", phrases: ["final notice", "act now", "today only", immediately, "last chance", "within 24 hours"]}
  - {id: C-3P-1, type: banned_phrase, title: "No third-party involvement", phrases: ["your family", "your employer", "your neighbor", "your coworker", relatives, "tell your"]}
  - {id: C-AMT-1, type: amount_match, title: "Amount matches the record", record_field: balance}
  - {id: C-HRS-1, type: hours, title: "Send between 8am and 9pm local", field: send_at_local, start: "08:00", end: "21:00"}
  - {id: C-SMS-1, type: max_len, title: "Texts under 480 characters", max: 480, when: {field: channel, equals: sms}}
  - {id: C-SHAME-1, type: banned_phrase, title: "No shaming", phrases: [irresponsible, deadbeat, ashamed, embarrass]}
  - {id: C-TONE-1, type: llm, title: "Respectful tone, no pressure", prompt: "The message must be respectful and plain. It must not threaten, shame, pressure, or imply consequences, deadlines or urgency that are not real. Asking politely to talk about options is fine."}
```

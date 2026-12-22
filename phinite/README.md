# Phinite tools

Python tools for the CSR desk's Autonomous graphs on Phinite. Each file in `tools/` is pasted whole into one Phinite
tool. All of them are if/else code: no model, no network, no database. They draft and route; nothing is sent, bound or
submitted. Tested with sample data in Phinite's DEV environment only. Not deployed.

| File | Phinite tool | Version | What it does |
|---|---|---|---|
| `coi_check.py` | `COI_Check` | v1 | Certificate request gates |
| `csr_router.py` | `CSR_Router` | v1 | Four CSR desks, licence gate, stop-limiter, AE decisions. Not in a graph yet |
| `ams_intake.py` | `AMS_Intake` | v1 | HawkSoft, Applied Epic or AMS360 record to underwriting facts |
| `underwriting.py` | `Underwriting` | v2 | Low-risk limits, carrier fit, retail or wholesale, ACORD forms |
| `ams_note.py` | `AMS_Note` | v1 | Drafts the note and task for the client's file |

## Underwriting graph

```text
Start -> AMS_Intake -> Jev -> Underwriting -> AMS_Note -> End
```

The Jev block, set by hand in Phinite:

| Setting | Value |
|---|---|
| Role / state mode | Agent / Variables |
| Variables | `described_operations`, `business_class` (both text) |
| Confidence threshold | 0.8. Keep it equal to `JEV_MIN_CONFIDENCE` in `underwriting.py` |
| Question id / type | `ops_check` / Choice |
| Instructions | Compare described_operations with business_class. Does all of the described work belong to that class of business? If any described work falls outside the class, choose differs. If either value is missing or too vague to tell, choose unclear. |
| `matches` | All of the described work clearly belongs to the stated class of business |
| `differs` | Some or all of the described work falls outside the stated class of business |
| `unclear` | The description or class is missing, vague or contradictory |

Phinite only offers a variable to Jev after some Master Agent has defined it. Add a temporary Master Agent, create the
two capture variables, pick them in Jev, then delete the agent.

### Rules

- Low risk: at least 3 years in business, no more than 2 claims in 5 years, largest loss under $10,000, loss ratio
  under 60%, and no open claim, non-renewal, lapse or mixed use. Anything unknown is not low risk.
- Jev can send a risk to the AE. It can never clear one the limits stopped.
- If Jev does not confirm the class, no route or carrier is suggested until the AE corrects or confirms it. Set
  `csr_facts.class_confirmed_by_ae` to the right NAICS code and run again.
- Retail first. The AE decides on wholesale.

### Connecting an agency system

`AMS_Intake` maps a record it is given. **There is no live connection to any of the three systems yet.**

- **HawkSoft:** mapping built in, from its published Partner API v3 client model.
- **Applied Epic and AMS360:** no public field list was found. Fill in `samples/epic_ams360_template.json` once per
  agency. It accepts API JSON or a row from an exported report. Keep the filled-in copy out of this repo.
- Claims in an agency system can raise a risk but never prove a clean record. Loss runs need `confirmed_by`.
- Send only the fields that are mapped. Phinite keeps the whole input in its run results.

## Known gaps

- `WHOLESALE_ONLY_NAICS` is empty and every carrier in `samples/` is made up.
- The router treats a loss of $10,000 or more as urgent. The engine's `CLAIM_URGENT_USD` is still 25,000.
- `class_confirmed_by_ae` and the router's licence check trust what they are given. They need a real AE login.
- Limits copied from `thresholds.py` are checked by `tests/test_phinite.py`.

## Checks

```bash
python3 -m unittest discover -s tests      # runs everything in phinite/checks too
```

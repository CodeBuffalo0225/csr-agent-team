# Phinite tools

Python tools for the CSR desk's Autonomous graphs on Phinite. Each file in `tools/` is pasted whole into one Phinite
tool. All of them are if/else code: no model, no network, no database. They draft and route; nothing is sent, bound or
submitted. Tested with sample data only. CSR Desk 2.0 is deployed to Phinite's DEV environment; nothing is in UAT or PROD.

| File | Phinite tool | Version | What it does |
|---|---|---|---|
| `coi_check.py` | `COI_Check` | v1 | Certificate request gates |
| `csr_router.py` | `CSR_Router` | v1 | Four CSR desks, licence gate, stop-limiter, AE decisions. Bundled into the Desk 2.0 tools |
| `ams_intake.py` | `AMS_Intake` | v1 | HawkSoft, Applied Epic or AMS360 record to underwriting facts |
| `underwriting.py` | `Underwriting` | v3 | Low-risk limits, carrier fit, retail or wholesale, ACORD forms |
| `csr1_documents.py` | `CSR1_Documents` | v1 | Desk 2.0: loss runs, COI and ACORD |
| `csr2_renewals.py` | `CSR2_Renewals` | v1 | Desk 2.0: renewals, policy check, dec pages, exclusions |
| `csr3_new_business.py` | `CSR3_New_Business` | v1 | Desk 2.0: quote intake and mixed use |
| `csr4_client_service.py` | `CSR4_Client_Service` | v1 | Desk 2.0: service changes, status questions, claims |
| `ae_desk.py` | `Account_Executive` | v1 | Desk 2.0 endpoint: AE packet, AE decisions, stop-limiter |
| `ams_note.py` | `AMS_Note` | v1 | Drafts the note and task for the client's file |

## CSR Desk 2.0 graph

```text
Start -> CSR1 -> CSR2 -> CSR3 -> CSR4 -> Jev -> Underwriting -> Account_Executive -> End
```

- Every ticket passes all four desks. Each desk's code checks whether the ticket is its own and otherwise answers
  `not_mine`. The desks are in a line because Phinite refuses several lines out of Start ("Only one start vertex
  allowed") and follows only one line out of a tool. A missing desk halts the ticket at the AE.
- Jev uses the settings below. It runs on every ticket and is ignored on anything that is not a quote.
- An AE decision goes back in as a new run: `trigger_type: "ae_decision"`, the same ticket, and `ae_decision` (see
  `checks/check_desk2.py`). The caller keeps the `revisions` count between runs. There is no database to keep it.
- The desk tools are bundles. Edit `desk2/`, then run `python3 phinite/desk2/build.py`. Never edit the built files.
- Samples: `samples/desk2-*.json`.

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

- Low risk: at least 3 years in business, no more than 2 claims in 5 years, largest loss under $10,000 (commercial auto: under $1,000), loss ratio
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
- `class_confirmed_by_ae` and the router's licence check trust what they are given. They need a real AE login.
- Limits copied from `thresholds.py` are checked by `tests/test_phinite.py`.

## Checks

```bash
python3 -m unittest discover -s tests      # runs everything in phinite/checks too
```

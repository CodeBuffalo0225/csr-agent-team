# Agency CSR Desk: Architecture

A Claude Code plugin any agency installs (`docs/DEPLOYMENT.md`): ten CSR agents (plus CSR 11, policy checking) and an AE feedback loop for a commercial-lines agency. The goal is that the AE opens one
packet per ticket, sees what is on fire first, and approves, sends back or rejects in a minute. CSRs
can use the same desk: every step a CSR does by hand here is a step they can check instead of type.

**One rule underneath everything: the model routes and writes; the engine computes and decides.**
Completeness, dates, limits, loss math, renewal timing, caps and every routing branch live in code
(`engine/csrdesk`, Python 3.9 standard library). Agents do the parts that need language: reading a dec-page
PDF, judging a carrier's appetite, and wording an email. Every agent output passes a schema gate, and every
figure in prose passes a grounding gate.

## 1. The workflow

```mermaid
flowchart TD
    IN[Inquiry: email / call / portal] --> T{ticket type}
    T -->|QUOTE| C1[CSR 1 Intake<br/>completeness by line, ACORD map]
    T -->|RENEWAL<br/>from CSR 6 sweep| C6[CSR 6 Renewals<br/>ladder 120/90/60/45/30/15]
    T -->|COI| C9c[CSR 9 Dec pages]
    T -->|SERVICE| C5s[CSR 5 Client desk]
    T -->|CLAIM| C7[CSR 7 Claims FNOL]
    T -->|POLICY_CHECK<br/>issued policy arrives| C11[CSR 11 Policy check<br/>issued vs proposal] --> C10p[CSR 10 issued forms] --> C8

    C1 --> C5v[CSR 5 Verify<br/>NHTSA VIN decode, Census geocode]
    C5v --> C2[CSR 2 Loss runs]
    C2 --> Q4{prior policies?}
    Q4 -->|yes| C9[CSR 9 Dec-page review]
    Q4 -->|no: new venture| C10
    C9 --> C10[CSR 10 Exclusions]
    C10 --> Q6{any line ready?}
    Q6 -->|yes| C3a[CSR 3 ACORD apps] --> C4[CSR 4 Market]
    Q6 -->|no| ASK
    C4 --> ASK{anything outstanding?}
    ASK -->|yes, asks < 3, not a repeat| C5i[CSR 5 one client request]
    ASK -->|no| C8
    C5i --> C8

    C6 --> L{lapsed?}
    L -->|yes| ESC
    L -->|no| R120[≤120d: CSR 2 + CSR 9] --> R90[≤90d: CSR 10] --> RM{remarket fork<br/>rate ≥10% · LR ≥0.60 · non-renewal<br/>HIGH gap · exclusion}
    RM -->|yes| C4r[CSR 4 Market] --> R45
    RM -->|no: renew as-is| R45{≤45d?}
    R45 -->|yes| C5n[CSR 5 renewal notice<br/>CSR 6 → CSR 5] --> C8
    R45 -->|no| C8

    C9c --> C10c[CSR 10 project exclusions] --> C3[CSR 3 COI gates → ACORD 25 draft]
    C3 -->|gate fails| ESC
    C3 --> C8

    C5s --> SQ{change type}
    SQ -->|coverage change| END1[endorsement request draft] --> C8
    SQ -->|policy question| C9s[CSR 9 + CSR 10] --> C8
    SQ -->|name change| ESC

    C7 --> CU{injury, ≥ $10k or unknown<br/>or no policy?}
    CU -->|yes| ESC
    CU -->|no| C10l[CSR 10 loss facts] --> C8
    ESC[[FAST LANE: escalation]] --> C8

    C8[(CSR 8 Records<br/>only writer · dedup · append-only)] --> AE{{AE review packet}}
    AE -->|APPROVE + scoped approvals| DONE[human releases drafts]
    AE -->|REVISE → CSR n + note| BACK[rerun from CSR n] --> C8
    AE -->|REJECT / ESCALATE| CLOSE[closed / principal]

    LIM[/Stop-limiter: checked before every step/] -.-> C1 & C6 & C9c & C5s & C7
    LIM -.->|HALT| AE
```

Two kinds of connection, kept separate on purpose:

- **Control is hub-and-spoke.** Only the router (`routing.py`) moves a ticket from one agent to the next,
  and it records a rule id for every move. This is what makes the stop-limiter enforceable and the trail
  auditable.
- **Messaging is a mesh.** Every CSR can NOTIFY, REQUEST or REPLY to every other CSR and the AE
  (`schemas.check_message`). Messages inform; they never move control. CSR 2 telling CSR 4 about a large
  loss does not make CSR 4 run (there's a test for that).

Ten agents freely handing work to each other is 90 directed channels with no owner. That is how agent
teams loop forever. "All in communication" here means everyone can talk; one place decides.

## 2. The agents

| # | Agent | Owns | Engine does (code) | Model does (subagent) |
|---|---|---|---|---|
| 1 | Intake | quote inquiries | completeness per line (`REQUIRED_BY_LINE`), blocking vs non-blocking gaps, ACORD form map, umbrella underlying check | turn an email into a ticket; propose NAICS from the description |
| 2 | Loss runs | loss history | status per line (current / stale >90d / short of 5 policy terms / missing / new venture / new line), incurred, loss ratio (only when premium covers the window), large losses → AE (≥ $10k; commercial auto ≥ $1k) ≥ $25k, carrier request letters + LOA ask | transcribe carrier loss-run PDFs |
| 3 | COI & ACORD | certificates, applications | COI gates in order (policy in force → dec reviewed → no HIGH gap → no CRITICAL exclusion), ACORD 25 field set with AI/WOS = Y only where endorsed; ACORD 125/126/127/129/130/131/140 field sets | map field sets into the agency's licensed forms/AMS |
| 4 | Market | carrier research, go-to-market | hard filters from the agency appetite file (line, state, NAICS, revenue band, AM Best ≥ A-, verified ≤ 365 days), weighted total, floor 60, cap 5 | five 0-5 judgments per eligible carrier, cited |
| 5 | Client desk | everything the client sees or supplies | VIN check digit → NHTSA decode → ISO size class (unresolved if the GVW band straddles a class); Census geocode; one consolidated, deduped request (max 3); renewal notice; service-change if/else | wording |
| 6 | Renewals | the book | sweep at ≤120 days; rungs due; **NOTIFY CSR 5 at 45 days**; remarket fork; lapsed → escalate | none needed |
| 7 | Claims | FNOL | policy in force on date of loss; URGENT (injury, ≥ $10k or amount unknown); late notice (>30 days); ACORD 1/2/3 FNOL draft; NOTIFY CSR 6, 2, 8 | intake from a phone note |
| 8 | Records | the database | the **only writer**: masked account, FEIN as a hash, dedup FEIN → name+ZIP, append-only events (DB triggers) | reconcile conflicts for the AE |
| 9 | Dec pages | what coverage says | limit shortfalls (with umbrella check), AI/WOS/PNC endorsement presence by ISO form number or phrase, claims-made flag; missing dec → request, never "looks fine" | PDF → structured dec page |
| 10 | Exclusions | what coverage removes | review prompts by operation (landscaper: pollution, snow; contractor: residential, action-over, subcontractor; restaurant: assault & battery, liquor) and by loss facts; residential exclusion on a residential COI → CRITICAL | read the actual form wording |
| 11 | Policy check | issued policy vs what was sold | field-by-field compare: lower/missing limit, higher deductible, dropped form or endorsement, new exclusion, carrier/term change, higher premium are HIGH and hold the policy; better-for-client differences are LOW | none; CSR 9 transcribes the issued dec page |
| AE | Account executive (human) | decisions | the packet, ordered: escalations → halts → drafts awaiting release → outstanding | ae-briefer explains and writes the decision JSON |

## 3. if/else, all of it in code

Every branch is in `routing.py` (between agents) or in the worker (inside a desk). Rule ids appear in the
packet and the audit log.

**Global forks**
- **F-1 escalate:** any step returns `escalate`, so the ticket skips the remaining steps (except *essential*
  instant checks, such as CSR 10/9 on a claim), CSR 8 records, and the AE gets it now.
- **F-2 plan complete:** CSR 8 records, then AE review.

**QUOTE:** R-Q1 intake → R-Q2 verify *if* vehicles or addresses → R-Q3 loss runs → R-Q4 dec review *if* prior
policies (else a new venture) → R-Q5 exclusions → R-Q6 ACORD apps *if* at least one line ready → R-Q7 market *if*
at least one line ready → R-Q8 client request *if* anything is outstanding.

**RENEWAL:** R-R1 ladder → *if lapsed* fast lane → R-R2/R-R3 loss runs + dec page *if* ≤120d → R-R4 exclusions *if*
≤90d → R-R5 market *if* ≤90d **and** the remarket fork holds → R-R6 client notice *if* ≤45d → R-R7 client request *if*
anything is outstanding.

**COI:** R-C1 dec review → R-C2 exclusions *if* a project is named → R-C3 COI gates (first failure escalates:
no policy in force · dec not reviewed · requirement exceeds dec · critical exclusion).

**SERVICE:** coverage change → endorsement request (AE approves submission); add driver needs license, DOB
**and signed MVR consent** first; add vehicle → VIN decoded first; policy question → CSR 9 + 10 → AE (CSR 5
never interprets coverage); name change → AE (new entity = new insured); address/billing → CSR 5
confirmation.

**POLICY_CHECK:** R-P1 compare issued vs proposal → any HIGH mismatch escalates (the policy is held) → R-P2 exclusions on
the issued forms (essential) → R-P3 client request *if* anything is outstanding. No dec page yet → CSR 9 transcribes it first.

**CLAIM:** no policy on the date of loss → AE as a coverage question (the client is never told "not
covered") · injury, ≥ $10k or amount unknown → URGENT · reported >30 days late → late-notice flag · otherwise FNOL draft.

## 4. Stop-limiters

Checked before every step (`limiter.py`). A halt is never a silent stop. CSR 8 records the ticket and the
AE gets the packet with the reason. All numbers live in `thresholds.py`.

| Code | Trips when | Why it exists |
|---|---|---|
| KILL_SWITCH | `data/runtime/STOP` exists | the agency can stop everything in one move |
| WALL_CLOCK | desk time since receipt or since the last human hand-back (AE revise, client reply) exceeds the SLA: COI 4h · claim 2h · service 24h · quote / policy check 72h · renewal 30d | a stuck ticket becomes a person's job; the AE's or the client's wait is never counted against the desk |
| MAX_HOPS | > 40 steps | the absolute ceiling |
| STEP_REVISIT | one step runs > 4 times (1 + 3 revisions) | rework without progress |
| PING_PONG | the last 6 steps alternate between two agents | defensive: today's plans are linear, so this guards future plans and hand edits |
| MESSAGE_STORM | > 80 bus messages | a loop that talks instead of acts |
| CLIENT_ASK_CAP | a 4th *new* info request to the client | after three emails, the AE calls; an identical list is re-shown as a draft but never counts and never trips the cap |
| BUDGET | > 40 outside calls / 12 record writes per ticket (spine S9; every CSR 8 record is a write) | cost runaway |
| AE_REVISION_CAP_CSR / _TOTAL | > 3 send-backs to one CSR / > 6 per ticket | the AE↔CSR loop needs a conversation, not another revision |

## 5. The AE feedback loop

`bin/csr decide <ticket> <decision.json>`:

- **APPROVE** with scoped approvals (`"issue_coi:C-2001/0"`): one approval, one action, one draft (spine S8).
  Approvals ride only on APPROVE, must name a draft that exists and passed the grounding gate, and are bound to
  that draft's exact content (a digest): if the draft changes, the approval no longer counts. Release also
  requires the ticket to be CLOSED_APPROVED. `bin/csr release` denies while the agency's `live` switch
  (`data/runtime/desk.json`) is off. Drafts-only is the default; there is no CLI flag to turn it on.
- **REVISE → CSR n + note:** the engine reruns that CSR's step and everything after it, the note travels to
  the CSR, CSR 8 re-records, and the AE gets a fresh packet. With updated ticket data ("dec page attached") it
  reruns from intake, because new data can change every earlier conclusion.
- **REJECT / ESCALATE:** closed, or sent up to the principal.
- **Client replies** come back through `bin/csr refresh`. Same ticket, new data, rerun from intake, with
  counters carried over so refreshes can't loop forever.

## 6. Guardrails that are code

- **IRREVERSIBLE acts** (`policy.py`): bind, issue, certify, submit, endorse, cancel, non-renew, file a claim,
  pay, pull an MVR or credit report, send, plus anything unrecognised (fail closed). Each needs the AE's
  approval scoped to `<tool>:<ticket>/<draft>`.
- **Grounding gate** on every draft: one figure not traceable to the record or computed output and the
  draft is discarded whole. A model can't round a $1M limit into "$2M".
- **Schema gate** on every record; a model can't supply a total, tier, score, rank or age (spine S2).
- **PII**: license numbers and DOBs (DPPA), FEINs (GLBA) are masked at intake, including SSN/FEIN/license
  patterns pasted into free text. The FEIN is stored only as a keyed HMAC (per-install secret), so the digest
  can't be brute-forced, and two different FEINs never merge into one account however alike the names. Errors
  never echo a DOB. Tests prove no raw value reaches run state, the DB or the audit log.
- **Honest degradation**: no appetite file → `needs_key`, not carriers from memory; NHTSA/Census down →
  `unavailable`, not an empty schedule; unknown premium history → loss ratio `None`, not a ratio over the
  wrong window.
- **Audit**: hash-chained JSONL per ticket, and the run state carries the chain head: an edited line, a cut-off
  tail or a replaced file fails `bin/csr audit`.
- **COI wording**: the requester's description goes on a certificate only if it makes no coverage statement
  (insured status, waiver, primary, limits, amounts); otherwise the AE words it. ADDL INSD / SUBR WVD are Y only
  for blanket "where required by written contract" wording; a scheduled form (CG 20 10, CG 20 26, CG 24 04 ...)
  needs the AE to confirm the holder is on its schedule; a form for another relationship (CG 20 11) counts for
  nothing. Relying on an umbrella requires the umbrella on the certificate. Property goes on ACORD 24/27/28.
- **Spine conformance**: the shared spine-spec v1.1.0 vectors (63/63) run in the test suite against the
  production gates, plus tests proving that breaking a gate turns its vectors red.

## 7. Improvements I'd make (AE-to-engineer view)

These are changes to the workflow as specified, ordered by how much AE time they save. The ones marked
*built* are already in this repo.

1. **Start renewals at 120 days, not 45.** *Built:* the 45-day CSR 6 → CSR 5 hand-off is kept exactly as
   specified, but the ladder starts loss runs and the dec-page baseline at 120, exclusions and the remarket
   decision at 90, submissions at 60. Commercial markets often need weeks to quote. A remarket that starts at
   45 days lands on the AE's desk at day 10.
2. **Hub-and-spoke control, mesh messaging.** *Built.* "All in communication" without a single router is how
   agent teams loop and how nobody can say why a ticket went where it did.
3. **CSR 8 as the only writer.** *Built.* Ten agents half-updating one record is the duplicate-insured problem
   every AMS already has.
4. **One client voice.** *Built:* every CSR's questions merge into one CSR 5 email, deduped, max three. Clients
   who get four emails from four CSRs stop answering.
5. **Add CSR 11, policy checking.** *Built.* The ten roles skip the biggest E&O control in an agency: comparing the
   issued policy against the proposal and binder. It reuses CSR 9's dec-page parser, and every mismatch goes to
   the AE before the policy goes to the client.
6. **A certificate-holder library.** Repeat holders (property managers, GCs) send the same requirements every
   time. Store them per holder; a COI request from a known holder runs the gates with no CSR touch.
7. **Merge CSR 9 + CSR 10 output into one coverage review for the AE.** They stay separate agents (different
   skills), but the AE should read one gap list, not two.
8. **Premium-audit prep (WC/GL).** 60 days before audit, CSR 5 collects payroll and sales by class, so the
   audit doesn't produce a surprise bill.
9. **Wire the AMS and the carrier side.** *Export built* (`bin/csr ams export`: masked accounts, tickets and events as
   neutral import files); the live connector is `needs_key` until the agency picks its AMS. CSR 8 to Applied Epic / HawkSoft / EZLynx / QQCatalyst /
   NowCerts through a connector (writes are classified WRITE). Carrier download and status through IVANS or the
   carrier portals (all submit/endorse/file tools are IRREVERSIBLE).
10. **Measure, then claim.** *Harness built* (`bin/csr replay`): closed tickets with what the CSRs actually did,
    scored as agreement. Log turnaround per ticket type from the audit trail before stating any time saved.

## 8. Operations: what the agency loads

The desk ships with none of the agency's own data, on purpose. Each piece has a template, a validator, and an
honest state until it's loaded.

| Data | Load into | Check with | Until it's loaded |
|---|---|---|---|
| Markets: appointed carriers + wholesalers/MGAs | `data/agency/markets.csv` (template alongside) | `bin/csr setup validate` | appointment and admitted status unchecked, noted in every market step |
| Carrier appetite | researched per market (`setup research` → `propose`), confirmed by a person (`setup confirm`) into `data/appetite.csv` | `bin/csr appetite` | CSR 4 is `needs_key`: no carriers from memory |
| Agency profile (producer, NPN, states/lines written, AMS, compliance owner) | `<home>/agency/agency.json` via `bin/csr init` | `bin/csr readiness` | no producer block on certificates, no email signature, readiness NOT READY |
| State notice periods + surplus-lines diligent effort | shipped `data/state_rules.csv`, `data/surplus_lines_rules.csv`: **NJ, NY, CT notice and NJ, NY, PA surplus researched and cited 2026-10-13**; compliance confirms into the agency home with `bin/csr rules confirm` | `bin/csr rules`, `readiness` | other states: "Data gap"; shipped rows: "Confirm: compliance has not confirmed it" |
| AMS: Applied Epic (primary), HawkSoft, EZLynx | `data/agency/ams.json` + token env var, after the vendor grants API access | `bin/csr ams status`, `ams preview` | `needs_key`; `bin/csr ams export <dir>` writes masked import files |
| Closed tickets for evaluation | `data/runtime/replay/` (gitignored: real tickets hold PII), format in `replay.py` | `bin/csr replay data/runtime/replay` | only the six SAMPLE replay cases exist |

Every agency file lives in that agency's home (`$CSR_DESK_HOME`, `paths.py`); `bin/csr readiness` is the single
checklist that says READY or names each remaining step with its fix. The plugin hook (`guard.py`) asks a person
before any irreversible connector call and refuses agent edits to the human-only files and commands. A state-rule value nobody verified would be a legal claim the engine made
up, so rows without a source URL and verified date are rejected, rows older than a year are flagged stale, and
researched rows stay "unconfirmed" until compliance signs them. Step-by-step with sources: `docs/DEPLOYMENT.md`.

## 9. Production readiness

```
PRODUCTION READINESS — agency CSR desk
1. Clear Goal .............. ✅  one job per CSR, testable outputs; AE packet is the success surface
2. Trusted Tooling ......... ⚠️  NHTSA + Census real and tested; AMS export built, live AMS/carrier/email not wired (drafts only)
3. Strong Context/Memory ... ✅  ticket state persisted per ticket; outputs of earlier steps feed later ones
4. Guardrails/Approvals .... ✅  schema, grounding, fork, scoped approval, PII masking, fail-closed classifier
5. Evaluation/Testing ...... ⚠️  tests incl. 63 spine vectors + replay harness; replayed on SAMPLE cases only
6. Observability/Audit ..... ✅  hash-chained audit per ticket; rule id on every routing decision
7. Orchestration ........... ✅  explicit state machine, retries with backoff on outside calls, fast lane
8. Human Oversight ......... ✅  every IRREVERSIBLE act needs the AE; halts go to a human with context
9. Cost/Token Bounds ....... ✅  hop, visit, ping-pong, message, budget, revision and wall-clock caps

VERDICT: NEEDS WORK, for production. It's ready to run as a drafts-only desk on real tickets.
What remains is the agency's, not code: list its markets and confirm their researched appetite, have compliance
confirm the NJ/NY rules, obtain Applied Epic (or HawkSoft / EZLynx) API access, and replay 20 closed tickets.
```

## 10. Independent review (2026-10-13)

A fresh-context reviewer (read-only, not the builder) audited the desk and confirmed 15 findings, two
critical: requester text could put coverage claims on a certificate, and approvals were not bound to the
draft they approved (a regenerated or rejected draft could still release). Every finding is fixed and has a
regression test in `tests/test_review_regressions.py` built from the reviewer's own failure scenario. The
others: status-update tools classified READ; the wall clock charging the AE's and client's wait to the desk;
the residential gate keyed to operation words instead of the project; loss runs calling an established
business a new venture and judging freshness on the wrong carrier; the client-ask cap firing before dedup;
COI requirements on uncheckable lines passing silently; generous AI/WOS evidence; DB status, write budget and
audit truncation not matching these docs; an unsalted FEIN digest; masked placeholders marked "complete" on
ACORD apps; a loss ratio mixing out-of-window claims and unearned premium; service changes guessing the line;
and a market filter that let unknown revenue through.

## 11. What this is not

- It doesn't bind, issue, file, submit or send. Drafts only, until the agency sets `live` and the AE grants a
  scoped approval per act.
- It doesn't interpret coverage. CSR 9 and CSR 10 report what documents show; the AE and the carrier decide.
- It doesn't produce ACORD forms. ACORD forms are licensed. The desk produces field data for the agency's
  licensed forms or AMS.
- It doesn't recommend carriers from memory. No appetite file, no market list.

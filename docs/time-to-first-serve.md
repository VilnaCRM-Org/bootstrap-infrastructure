# Time to first serve

Record of S39.12 (FR-124, NFR-43). Fill a field only with a measurement or a
date taken from a run record. "Not measured yet" means no measurement exists;
nothing here is estimated.

NFR-43 planning value: at most 2 hours from an approved first apply to the
holding page. A measured time above 2 hours is flagged below as a gap against
NFR-43.

## Pipeline time (approved first apply to holding page)

| Field | Test | Prod |
| --- | --- | --- |
| Approved first apply (UTC, Asia/Tbilisi) | not measured yet | not measured yet |
| Holding page first answers 200 on apex and `www` (UTC, Asia/Tbilisi) | not measured yet | not measured yet |
| Pipeline time (hh:mm) | not measured yet | not measured yet |
| Against the 2 hour value of NFR-43 | not measured yet | not measured yet |
| Evidence (run URL, probe output) | not measured yet | not measured yet |

Flag: not applicable until a pipeline time exists. If it exceeds 2 hours, write
"gap against NFR-43" here with the cause.

## Dates of the first serves

| Milestone | Planned date | Actual date | Evidence |
| --- | --- | --- | --- |
| Holding page (apex, `www`, `app`) | not set | not measured yet | not measured yet |
| Website first serve (S19.6, P2) | not set | not measured yet | not measured yet |
| First API (end of P2) | not set | not measured yet | not measured yet |
| crm first serve (P4) | not set | not measured yet | not measured yet |

**Open owner input:** the planned dates stay "not set" until the product
owner gives them; no agent fills them in. Planned dates are set by the product owner. Human steps outside the pipeline
(about one working day) and name-server delegation (up to 48 hours) are not part
of the pipeline time.

## How to measure

1. Take the approval time of the first apply from the approved run.
2. Probe `https://<apex>/` and `https://www.<apex>/` from outside until both
   answer 200 with the holding page; record the first success time.
3. Pipeline time is the difference. Record both zones.

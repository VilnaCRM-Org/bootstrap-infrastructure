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

Test has no pipeline time and will not get one from the first build. It was built in many
approved applies from 2026-12-21 to 2026-12-23, with reviews between them, so the time
between the first approval and the first page does not measure the pipeline. The rebuild
drill S39.11 gives the first valid measurement. One approved `/pulumi test up` without a
reinstall took 6 min 36 s
([run 51215239961](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51215239961),
2026-12-23 01:07:55 to 01:14:31 UTC).

Prod gets no such measurement from the launch either: the website takes the apex and `www`
before any public host is opened, so the holding page never answers there.

## Dates of the first serves

| Milestone | Planned date | Actual date | Evidence |
| --- | --- | --- | --- |
| Holding page (apex, `www`, `app`) | not set | test: only `app`, 2026-12-23; prod: only `app`, 2026-12-23 | test: `https://app.vilnacrmtest.com/` served the holding page with 200 until step 7 of the [CRM launch](crm-launch.md); prod: `https://app.vilnacrm.com/` did too, from [run 51417762817](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51417762817) until step 13 there. In both, the apex and `www` never served it, because the website took them first |
| Website first serve (S19.6, P2) | not set | test: 2026-12-23; prod: 2026-12-23, `www` at 23:16 and the apex at 23:33 (Asia/Tbilisi) | test: `https://vilnacrmtest.com/version.json` names version 1.7.0, commit `614bbbba`; prod: `https://vilnacrm.com/version.json` names version 1.9.0, commit `bede51cc`. Applies: `www` in [run 51415048888](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51415048888), the apex in [run 51417762817](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/51417762817). The times are the first 200 measured from outside, at 19:16:44 and 19:33:51 UTC. The runs do not contain them |
| First API (end of P2) | not set | not measured yet | not measured yet |
| crm first serve (P4) | not set | test: 2026-12-25; prod: 2026-12-25, 23:38 (Asia/Tbilisi) | test: `https://app.vilnacrmtest.com/version.json` named version 0.3.0, commit `eeb5353e`, after the merge of 19:20 ([CRM launch](crm-launch.md), step 7); prod: `https://app.vilnacrm.com/version.json` names version 0.3.0, commit `1d6113dd`. The time in prod is the first answer of the CRM seen from outside |

**Open owner input:** the planned dates stay "not set" until the product
owner gives them; no agent fills them in. Planned dates are set by the product owner. Human steps outside the pipeline
(about one working day) and name-server delegation (up to 48 hours) are not part
of the pipeline time.

## How to measure

1. Take the approval time of the first apply from the approved run.
2. Probe `https://<apex>/` and `https://www.<apex>/` from outside until both
   answer 200 with the holding page; record the first success time.
3. Pipeline time is the difference. Record both zones.

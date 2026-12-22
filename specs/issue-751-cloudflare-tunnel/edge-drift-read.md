# Edge drift read token (issue 751 follow-up)

Prerequisite of `docs/contabo-provider.md` ("Drift and idempotence") before
`zeroTrust` or `edgeTls` is enabled in prod; raised by the review of PR #826.

## Decision

- A read-only, account-owned Cloudflare token per environment,
  `contabo-clusters-<env>-edge-read`, created by the owner-run
  `pulumi/state-backend` stack: Cloudflare Tunnel Read and Access: Apps and
  Policies Read on the account; Zone Read, DNS Read, Zone Settings Read and
  Zone WAF Read on only that environment's zone. Each group is the read twin
  of an admin-token edge group, one per edge type the nightly refreshes
  (tunnel and tunnel config: Tunnel Read; Access policy and application:
  Access Read; DNS record: DNS Read; WAF ruleset: Zone WAF Read; zone
  setting: Zone Settings Read), plus Zone Read. Never Tunnel Write (it can
  read connector tokens), no R2 group.
- Stored as `CLOUDFLARE_EDGE_READ_TOKEN` in new environments
  `contabo-<env>-drift` (no reviewer, admin bypass off, deployment branch
  policy `main` only), not in `contabo-test`/`contabo-prod`: their required
  reviewer would hold every nightly run (required reviewers apply to every job
  that references the environment). The job uses the plain
  `environment: contabo-<env>-drift` form, so GitHub enforces the branch
  policy before the job starts and records a deployment per run.
- The nightly runs two previews: the R2 pass (R2 read token, `--exclude` of
  the edge types) and the edge pass (edge token, `--target` of the same
  patterns). Pulumi v3.223.0 scopes the refresh to both flags (real captures
  `tests/fixtures/contabo_drift/g.json`, `h.json`). One report; any failed
  pass fails it. Tunnel connection outputs (`connections`, `connsActiveAt`,
  `connsInactiveAt`, `status`) are not drift.

## Amendment

NFR-1 of `specs/issue-707-770-cluster-drift/prd.md` ("no GitHub Environment
is added to or widened for drift") is amended: the drift job uses only its
own `contabo-<env>-drift` environment, which narrows the edge token to
default-branch code; `contabo-test`/`contabo-prod` stay untouched.

## Acceptance

- AC1: the state-backend program declares the two tokens with exactly these
  groups on exactly these resource keys, the two environments with the
  `main`-only policy, and the two environment secrets; nothing else changes.
- AC2: the drift job verifies the environment's branch policy before any
  secret, fails closed without the edge token, gives each Pulumi process one
  Cloudflare token, and analyses both previews into one report.
- AC3: `docs/cloudflare-access.md` no longer claims a plain preview shows an
  out-of-band change, and has an owned withdrawal procedure for the live
  objects and the host connectors.
- AC4 (owner, after merge or before): `make state-backend-preview` shows
  only the eight creates; `make state-backend-up`; the next nightly reaches
  the analysis for both environments.

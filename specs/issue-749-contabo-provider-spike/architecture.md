# Architecture: S38.1

## Layout

- `spikes/contabo-provider/Pulumi.yaml`, `__main__.py`: scratch program. Parameterized package `contabo` from `terraform-provider` `contabo/contabo` at the exact version. Scenario is a config value (`firewall`, `instance`, `reinstall`, `product-preview`), so each problem is one preview or apply. Resources carry `protect=False` and the display-name prefix `spike-749-`.
- `scripts/contabo_preapply_guard.py`: pure functions plus a small CLI (`pin`, `firewall`, `product`, `preview`, `sign`). It reads Pulumi preview JSON and Contabo API JSON from files and never calls the network itself. Output never contains credential values.
- `scripts/contabo_spike_run.py`: runner used by the workflow; drives `pulumi` for each scenario, reads the Contabo API for evidence and cancels only the instance ids created by this run (prefix as secondary filter; 212.90.121.155 hard-refused), see D2 and FR-9. It hard-refuses `up` and any non-preview command for the `product-preview` scenario. Network access is injected so unit tests use fakes.
- `.github/workflows/contabo-provider-spike.yml`: `workflow_dispatch` only. Jobs: `dispatch-guard`, `static` (guards and tests, no secrets), `live` (secrets, scratch stack with a local file backend, `if: always()` cleanup step).
- `docs/spikes/contabo-provider.md`: the signed record. Front matter holds `provider_version`, `reviewed_by`, `reviewed_on` and `content_sha256` of the body.

## Decisions

- D1: scratch state is a local file backend on the runner (no AWS, no Pulumi Cloud, no R2). Raw state is never uploaded; only a redacted evidence JSON is (FR-11).
- D2: if `pulumi destroy` returns 422 the runner cancels through the API only the instance ids it created (prefix is a secondary filter; 212.90.121.155 is hard-refused). A manual post-run API listing is the final backstop (FR-8, FR-9). The live job maps `CONTABO_CLIENT_ID`, `CONTABO_CLIENT_SECRET`, `CONTABO_API_USER`, `CONTABO_API_PASSWORD` to `CNTB_OAUTH2_*` in its `env:` only, and the workflow has `concurrency` with `cancel-in-progress: false`.
- D3: both scripts are under `scripts/*` and need 100 percent branch coverage; the Pulumi program is not imported by tests. The record's `sign` needs `reviewed_by` and `reviewed_on` to change, and the record is CODEOWNERS-reviewed.

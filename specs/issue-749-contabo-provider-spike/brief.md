# Brief: S38.1 Contabo provider spike and guards

Goal: try the pinned Contabo Terraform-bridge provider on scratch servers, record each of five known problems as reproduced or ruled out, and ship guards so the Pulumi stacks of E1 do not depend on a surprise.

## Scope

- Exact provider pin in a scratch Pulumi program at `spikes/contabo-provider/`.
- `scripts/contabo_preapply_guard.py` and `scripts/contabo_spike_run.py` (pure Python, 100 percent branch coverage) with five checks and an enforced run scope.
- `docs/spikes/contabo-provider.md`: the signed spike record, including the wrapper-script fallback (T38.1.3).
- A `workflow_dispatch`-only workflow that calls `./.github/workflows/dispatch-guard.yml` first (allowlist `Kravalg,dmytrocraft`), with the re-run condition on every other job. The guard is added by PR #779; this PR depends on it.
- A live run against the real Contabo account with at most 4 servers (planned: 2), torn down and cancelled afterwards.

## Out of scope

`platform/`, `renovate.json`, `tests/k3d/edge-spike/`, the benchmark VPS 8 at 212.90.121.155, any AWS resource, Cloudflare and R2.

## Purchase approval

Owner words: "I approve the testing of buying up to 4 VPs servers that we agreed on in plan". Only Cloud VPS 8 NVMe in the EU (the plan's node product; Cloud VPS 12 is never ordered; the `product_id` problem is tried by preview plus an API read only and the change is never applied, so no upgrade can be bought). Before the first order the exact count and the monthly total including VAT go into the session and the PR description.

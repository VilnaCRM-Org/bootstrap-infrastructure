# Evidence: k3d Traefik edge spike (S26.1, #623)

Source: GitHub Actions run https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/50618658685
(workflow `Edge Spike (k3d)`, artifact `edge-spike-report`), clean tree, head `c78bcbd6c54e712e9e9e1475b6a47d97a0ea6270`.
Edge verdict: **pass** (blocking criteria H2, H3, H4, H5a, H6, H9 all PASS).

| ID | Status | Criterion |
|---|---|---|
| H1 | PASS | one-command harness and cleanup |
| H2 | PASS | canary weights |
| H3 | PASS | trusted client address |
| H4 | PASS | forged client headers removed |
| H5a | PASS | edge admits only cloudflared |
| H5b | FINDING | forged CF-Connecting-IP without policy |
| H6 | PASS | website HTTPRoute path |
| H7a | FINDING | downstream PROXY v2 |
| H7b | N/A | upstream PROXY v2 |
| H7c | FINDING | TLSRoute passthrough |
| H8 | PASS | report |
| H9 | PASS | ClusterIP exposure |
| H10 | PASS | hostPort and ServiceLB Local switches |
| H11 | PASS | replicas, PDB, rolling restart |
| H12 | FINDING | certificate rotation |
| H13 | PASS | backend NetworkPolicy |

`FINDING` rows are recorded non-blocking behaviours for S26.5 (see `report.md`). `N/A` means the behaviour is not reachable through the Gateway API path.
Earlier runs on `7c03ea8` (H2 weight 100 and H6 website 503) and `e49e490` (stale image digest in H1) failed and led to the settle/warm-up and digest fixes.
Contract clause (b) is confirmed: H4 case 3 passes and every alias header arrived in the positive control. The other items the run settled are in `tests/k3d/edge-spike/README.md` ("Confirmed by the live run").
The `cloudflared` tunnel is emulated by an in-cluster client; no cloud account was used.

# Evidence: S26.1 live k3d run

`report.json` and `report.md` come from `make test-edge-spike` on a clean tree at commit
`2524e8ca45e1af3cabebc66e026afd099258cf09` (local k3d v5.9.0 cluster `edge-spike`, 2026-12-17).
They hold no secret or key: pins, client versions, probe results, certificate fingerprints and image digests only.

Local client tools were kubectl v1.37.3 and helm v4.3.2, which differ from the pins (v1.32.13, v4.3.3); the
report records this as an H1 finding. The CI job installs the pinned tools with sha256 checks and runs in strict
mode; its artifact for the PR head replaces this file (the strict-mode run with pinned tools is the accepted evidence for N1).

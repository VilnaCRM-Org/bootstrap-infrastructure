# Stories (#792)

- S1: RI018/RI019 attach-order findings and blocking rule, with unit tests
  (`scripts/contabo_reinstall.py`, `tests/unit/test_contabo_reinstall.py`).
- S2: read-only network check script, Make target and unit tests
  (`scripts/contabo_network_check.py`, `Makefile`,
  `tests/unit/test_contabo_network_check.py`).
- S3: `Pulumi.rehearsal.yaml` `firewallAttach: true`; `Pulumi.main.yaml`
  comment states the later attach; docs (`docs/contabo-provider.md`,
  `docs/k3s-node-bootstrap.md`).

Done: `make test-coverage` green at 100%, unit tests prove each finding and
the blocking rule, docs state the order and the checks.

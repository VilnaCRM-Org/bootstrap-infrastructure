# Drift analyser fixtures

Trimmed from real `pulumi preview --refresh --expect-no-changes --json
--show-sames` output, captured with Pulumi v3.223.0 (the CI pin) on a local
file backend with a Python dynamic provider whose `read` returns a fake cloud
file (PR #805 review, 2026-12-21). Dynamic-provider blobs, stack traces and
machine paths were removed.

| File | Scenario | Expected status |
| --- | --- | --- |
| a.json | nothing changed | clean |
| b.json | out-of-band input and output change | drift |
| c.json | code-only change | pending |
| e.json | refresh error | failed |
| f.json | program error after a pending update | failed |

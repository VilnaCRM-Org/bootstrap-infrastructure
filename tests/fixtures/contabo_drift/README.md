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

The two-pass captures below (issue 751, edge drift read, 2026-12-22) use the
same setup with two resources, `r2one` and `edgeone`, whose `read` raises
whenever its "token" is not the one of its pass. Both prove that Pulumi
v3.223.0 scopes the refresh itself to `--exclude` and `--target`: the pass
succeeds although the other resource's read would fail.

| File | Scenario | Expected status |
| --- | --- | --- |
| g.json | R2 pass: `--refresh --exclude '**::edgeone'`, `edgeone` unreadable | clean |
| h.json | edge pass: `--refresh --target '**::edgeone'`, `r2one` unreadable, `edgeone` changed out of band | drift |

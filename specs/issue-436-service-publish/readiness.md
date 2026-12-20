# Readiness: S6.1 `service-publish.yml` (#436)

Date: 2026-12-18. Reviewer: independent Opus readiness gate (claude-router:gate),
fresh context, read-only. Verdict: **READY** (round 2). Round 1: REVISE (6 blockers).

## Round 1 findings and resolution

| # | Finding | Resolution |
| --- | --- | --- |
| 1 | `qemu-v10.2.3` binfmt tag fails PV004 | binfmt step dropped; local smoke proved BuildKit's built-in emulator runs arm64 `RUN` |
| 2 | PV014 location unspecified; new required keys break existing fixtures/tests | syft, buildx, `build_images` optional; PV014 runs only for the real `PINS_PATH` in `check`/`ci` |
| 3 | PRD/architecture disagree on PV014 workflows | PV014 limited to `service-publish.yml` |
| 4 | AC2 self-test passes on any failure | plain-log assertion: arm64 step `ERROR`, amd64 step `DONE`, plus empty catalog |
| 5 | verify step underspecified (attestation manifests, jq paths, HTTP registry) | exact jq paths on `.manifest.manifests`, `.SBOM`, `.Provenance`; `--builder publish`; `localhost:5000` everywhere |
| 6 | image name not bound to owner | GHCR target requires lowercased owner `vilnacrm-org` |

Notes handled: callers own concurrency (`cancel-in-progress: false` on main,
documented); registry release date unified; PV009 cases for new pins; GHCR
first-package caveat in docs.

## Round 2 non-blocking notes (carried into implementation)

- Match `ERROR`/`DONE` through BuildKit step numbers, not platform text; the
  arm64 fixture sleeps before failing so the amd64 step finishes first.
- The first self-test run on `ubuntu-24.04` shows whether a host binfmt handler or
  the built-in emulator is used.

## Traceability

Every SP-FR1–SP-FR12 and SP-NFR1–SP-NFR7 maps to tasks T1–T4 and test cases in
`epics-stories.md`.

## Unresolved external prerequisites

- AC1 against real GHCR (`ghcr.io/vilnacrm-org/<svc>@sha256` from a service main
  push) is proven only after merge, by the first real main push: S24.2 records it in
  the workflow test repository, and S16.2 repeats it for the gateway. This PR proves the same code
  path against the job-local registry. #436 must not be recorded as fully
  verified until that evidence exists.
- No cloud credentials, state, IAM or Pulumi stack changes are involved.

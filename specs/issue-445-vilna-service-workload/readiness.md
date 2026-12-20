# Implementation readiness: S7.2 (#445)

## Checklist (planner self-check)

| Item | Status | Evidence |
| --- | --- | --- |
| Story and AC adopted | PASS | Issue #445 text equals epics.md S7.2 (AC1 to AC3, helm-unittest, FR-41, FR-43). |
| Design proven | PASS | research.md E1 to E13 with the pinned helm 3.22.1, helm-unittest 1.3.0 and kubeconform 0.8.0 on a scratch prototype: renders, kubeconform with and without the CRD schema, strictness control, every schema and rule error text, null removal, the `oneOf` defect and helm-unittest multi-document behaviour. |
| Rollout validation plan | PASS | Vendored upstream CRD v1.10.2, sha256 `1562decc...7933`, converted strict (E3, E4); alternatives rejected with reasons (research options). |
| Pins meet S4.1 rules | PASS | v1.10.2 is 46 days old on 2026-12-20; v1.11.0 (11 days) is not used. No `platform/versions.yaml` change. |
| Recommended design changes justified | PASS | architecture section 2 table: flat `preStop` (E10), `containerPort`, no `metrics.path`, HPA opt-in without `spec.replicas`, PDB `maxUnavailable: 1`, `DoNotSchedule` with `Honor` and the hash key. |
| AC2/AC3 rule defined | PASS | architecture section 3 lists every downstream form and what rejects it. |
| S7.1 deferrals included | PASS | T16 (selector subset through the Rollout), T17 (pod-level token). |
| S7.1 regression handled | PASS | E12 found 8 S7.1 cases that break on multi-document output; Story B scopes them without removing assertions (T22); Story C removes hard-coded fixture counts. |
| Out-of-scope respected | PASS | brief Out list; no NetworkPolicy, monitoring, Jobs, HTTPRoute, `trafficRouting` or OCI work. |
| Repo guards known | PASS | 100 percent coverage via `make test-unit`, `make test-quality` (ruff, ty, radon/xenon), `make test-repo-hygiene`, `make test-dispatch-guards`, `make test-secrets`; the vendored CRD sits under `tests/charts/vendor/`, which Qlty's `**/vendor/**` exclude covers, which is outside `YAML_LINT_PATHS` and every structural scan, and which the `charts` service already mounts. |
| Requirements traced | PASS | epics-stories.md traceability table covers every S72-FR and S72-NFR. |
| Parallel plan | PASS | A then B (one implementer), C in parallel (disjoint files), D last. |
| Authorization | PASS | Local static checks only; no deployment, no credentials, no workflow change. |
| Dependencies | PASS | S7.1 (PR #783) is on main 99fb010, the branch base. |

## Assumptions

- Default values are the prod profile; test values set `replicas: 1` (in the
  service chart or the later umbrella values).
- Fixed replicas are the default; the HPA is opt-in after the P2 capacity
  measurements.
- Service images run as a numeric non-root user and fit a read-only root
  filesystem with a 64Mi `/tmp`.
- The Argo Rollouts add-on story will pin v1.10.2 or refresh the vendored CRD
  in the same pull request.
- The library version stays 0.1.0 until S7.11 defines releases.

## Open risks

1. Version drift between the vendored CRD and the future controller pin.
   Mitigation: the doc and `CRD_SOURCES` name the version; the add-on story
   must align them.
2. A 572 KB vendored YAML file: repository size and a possible `gitleaks`
   false positive in CRD descriptions. Mitigation: Story C6 runs `make
   test-secrets` after the commit; the file is byte-exact upstream, so no
   edits are allowed. Hosted Qlty skips it through `**/vendor/**`; if Qlty ever
   drops that default pattern, yamllint would flag the file and the fix is a
   reviewed Qlty exclude, never a reformat.
3. The converter skips `x-kubernetes-preserve-unknown-fields` objects and does
   not model `nullable`; a template that rendered `null` would fail LC007. The
   templates never render `null`.
4. helm-unittest `containsDocument` with `not` is inverted in 1.3.0 (E11); the
   suites avoid it. A plugin bump may change multi-document behaviour.
5. `DoNotSchedule` can stall a release on a full node; old pods keep serving.
6. With the HPA on, a new Rollout starts with 1 pod until the HPA acts.
7. The chart cannot inspect a service's liveness handler; documented as a
   service-review duty.
8. Superseded by 4113c9e: `helm.sh/chart` is no longer a pod label (pods use `vilna-service.podLabels`), so a chart bump does not restart pods. Former text: `helm.sh/chart` is a pod label, so a consumer chart version bump restarts
   pods (accepted; S7.1 label set).
9. Other worktrees (S7.3, S7.4) will edit `_all.tpl`, the schema and the doc;
   expect rebase conflicts.

## Independent review

Round 1 (readiness gate, 2026-12-20): REVISE with four findings. All four are
folded in:

| Finding | Severity | Fix |
| --- | --- | --- |
| 1. Hosted Qlty yamllint would lint the byte-exact vendored CRD under `tests/charts/crds/` | P2 | Path moved to `tests/charts/vendor/argo-rollouts-v1.10.2/rollout-crd.yaml`, covered by the existing Qlty `**/vendor/**` exclude; `.qlty/qlty.toml` unchanged; confirmed outside `YAML_LINT_PATHS` and every structural scan; Story C gains C6 (`make test-secrets`), C7 (local YAML and hygiene) and C8 (Qlty exclude present, config untouched). architecture sections 1 and 6, research option 1, prd FR12, epics-stories Story C. |
| 2. Slow CRD parsing in about 46 `run()` tests | P3 | Parse with `getattr(yaml, "CSafeLoader", yaml.SafeLoader)` as in `scripts/platform_tree.py`; an autouse synthetic-CRD fixture with its own hash replaces `plc.CRD_SOURCES`; only T19 and T21 use the real file. architecture sections 6 and 7, prd T19 to T21, Story C. |
| 3. `spec.names.kind` used in a file path unchecked | P4 | Pattern `^[A-Z][A-Za-z0-9]{0,62}$` checked before use; T20 gains a bad-kind case (`../Rollout`). architecture section 6, prd T20. |
| 4. Probe path pattern matches the empty string | P4 | `minLength: 1` on `probes.<kind>.path`; T4 gains the empty-path case. architecture section 2, prd T4. |

Round 2: pending.

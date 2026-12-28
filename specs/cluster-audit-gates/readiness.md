# Readiness

| Question | Answer |
| --- | --- |
| Does every requirement have a story and a proof? | Yes, see [epics-stories.md](epics-stories.md) |
| Does something else have to come first? | The pull requests #995 to #997 (#993 and #994 are merged in). They change the same files of `observability`, `databases`, `valkey`, `edge` and the digests, so this one is updated after them |
| New right in the cluster? | None. `platform/rbac` does not change |
| Who must approve? | The owner of `/platform/`: five projects may now hold a PodDisruptionBudget (`databases`, `flags`, `logs`, `observability`, `release-report`) |
| Can it be undone? | Yes, in two steps, because the projects change too: first everything but `platform/projects`, then that ([why](../../docs/observability.md#after-a-merge-that-also-changes-a-project)). Nothing with data changes in the first part |
| Independent review? | Acceptance: FAIL on 2026-12-29, its points are fixed here and need a second look. Security: PASS for the head `8934b7f33` only, its points G1 to G5 are fixed here |

## Proposals, not decided here

1. **The service chart:** make `resources.limits.cpu` required in `charts/vilna-service`, with a default of
   ten times the request, and a probe for a worker. It needs a release of the chart and changes in each service.
2. **An admission rule for the service namespaces:** not worth it now. The chart, the quota with its
   default limits and `service_render_rules.py` refuse the same faults before the merge. It would only catch an
   object that somebody makes by hand, and a wrong rule stops a release.
3. **The page of the audit:** Radar 1.23.1 hides a finding with a reason by the annotation
   `radarhq.io/ignore-checks: singleReplica` on that one object, with the identifiers of its checks. Then the page shows open
   points only. No check goes off for the others. It could be rendered next to the reasons; the first step is one add-on.

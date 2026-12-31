# Platform guardrails

The guardrails of epic E36 that need only the CI of this repository. Only the pin rule runs
in a check that the ruleset of `main` already requires (`Python static checks`). A maintainer decides
whether the others become required. GR001 to GR007 look at the add-ons, not at
`platform/tenancy`, which has its own checks.

| Rule | Fails on | Where it runs |
| --- | --- | --- |
| GR001 | RBAC with a wildcard, a ClusterRole, a secret read, `bind`, `escalate` or `impersonate`, a binding to a ClusterRole of somebody else, or a subject of a binding that PT015 does not pin, without a reason | `Platform checks` |
| GR002 | A stateful object without `Prune=false,Delete=false` and without a reason | the same job |
| GR003 | A stateful object that the pull request no longer renders, without the label `approved-config-change` | the same job |
| GR004 | A CRITICAL finding of Trivy in the rendered manifests without a reason | the same job |
| GR005 | A reason that is malformed, that nothing needs, or that allows too much | the same job |
| GR006 | An add-on that renders no workload in one of the two environments; a kind of an operator that the check does not know; a container without a CPU or memory request or limit, without a liveness or readiness probe, or that may run as root; a pod with a token that Kubernetes mounts by itself, or with a folder of the node; without a reason | the same job |
| GR007 | One pod in prod, or two without a PodDisruptionBudget or a spread over the nodes; in both environments a budget that blocks a drain; without a reason | the same job |
| Pin rule | A `uses:` that is not a full commit SHA | `Python static checks` |
| Registers | A layer, add-on or team without an owner, a secret without a date, a control without evidence, a deleted control | `Cost delta and controls` |
| Cost | A monthly total over the cap, or a price scenario that is gone | `Cost delta and controls` |

Run them locally:

```bash
make test-platform-versions
```

```bash
make test-platform-guardrails
```

## Reasons

`make test-platform-guardrails` renders each add-on for test and prod with `enabled=true`,
so an add-on that is still off is checked too. The reviewed reasons are in
[`platform/guardrails/reasons.yaml`](../platform/guardrails/reasons.yaml). For most
add-ons `platform/rbac/` (PT015) pins the exact rules; the reasons say why. An add-on that is
not in `RBAC_PINNED`, such as `argocd`, can get a new rule of a kind that its reason allows. GR001 also has no
rule for `pods/exec`, `serviceaccounts/token` or a write to a Secret: PT015 or the review must catch those. When a pull request
fails, first try to make the right smaller. Add a reason only when that is not possible.

## Workloads

GR006 and GR007 ask of every add-on what the audit of the [cluster view](cloudflare-access.md#cluster-view) asks of
the live clusters, before the merge. The names in `allow` are what the check prints. **First fix it:**

| Finding | The fix |
| --- | --- |
| `cpu-limit`, `memory-limit`, `cpu-request`, `memory-request` | Set them. A CPU limit that is too low slows a pod down without an error: take at least ten times the use at rest and never less than 500m |
| `liveness`, `readiness` | An address, a port or a command that the pinned version documents. Never invent one. A liveness probe must not look at another service, and gives a start enough time |
| `token` | No API: `automountServiceAccountToken: false`. With the API: the same, and a projected volume with a token of one hour at `/var/run/secrets/kubernetes.io/serviceaccount`, only in the container that needs it. `platform/addons/holding-page` is the first case, `platform/addons/cert-manager` the second |
| `root`, `host-path` | `runAsNonRoot: true` and another volume |
| `single-replica` | Two pods in prod, when the program has no state or elects a leader. Look first at what two of them do twice: messages, samples, work |
| `no-budget`, `no-spread` | A PodDisruptionBudget with `maxUnavailable: 1` and `unhealthyPodEvictionPolicy: AlwaysAllow`; `topologySpreadConstraints` over `kubernetes.io/hostname` |
| `no-containers` | A pod template without a container is a mistake in the chart |
| `unknown-kind` | Look at what the operator makes of the kind. Then add it to `NO_PODS`, or read it as its pods, in `scripts/platform_workloads.py` |
| `renders no workload` | The chart hides its pods in that environment. An add-on that has none by design goes into `NO_WORKLOADS` of `scripts/platform_guardrails.py`, as `<name>/<env>` when that is so in one environment only |
| `bad-budget` | Never a budget for one pod, two budgets for the same pods, or one that allows no eviction: a drain would wait for ever |

A reason is for what cannot be fixed, or where the fix does nothing or does harm. It says why. When
the cause goes away, GR005 asks to remove the entry. A reason that only test needs has `env: test`, so that it does
not hide the same gap in prod.

- **Test has one node**, so a second pod there protects nothing. GR007 asks for copies only in prod,
  and no add-on needs a reason for its one pod in test. The audit of the cluster view still shows them.
- The check reads an operator's custom resource (CloudNativePG, Barman, VictoriaMetrics) as the pods
  that come out of it, and does not ask for what the operator always sets. That list is in
  `scripts/platform_workloads.py`; look at it again when an operator gets a new version. Any other
  kind with a pod template is judged like a Deployment. A kind of a **new** operator, in an API group that the script
  does not name and without a pod template, is not seen: add its group with the add-on.
- It sees neither k3s with its own pods nor `platform/tenancy`. A service gets these rules from the
  [library chart](vilna-service-chart.md), where a CPU limit is optional.

## Stateful objects

Stateful are Namespaces, volumes and claims, CRDs, a StatefulSet with claim templates, and
the custom resources of CloudNativePG, Strimzi and VictoriaMetrics that hold data. A new
kind goes into `STATEFUL_KINDS` of `scripts/platform_guardrails.py`.

A move to another add-on or namespace counts as a removal, because the new object starts
empty. GR003 compares what the base branch and the pull request render with their committed
values. To remove such an object on purpose:

1. Make a backup and prove that it restores.
2. A maintainer reviews the removal and adds the label `approved-config-change`.
3. Run the failed job again. It reads the labels at that moment.

With both options Argo CD leaves the object in the cluster, so delete it there by hand, with the
approval of [`vilna-stateful-delete`](admission-policies.md#deleting-what-holds-data). A
push after the label keeps the label: check the diff again before the merge.

## Pin rule

Every `uses:` in `.github`, of a workflow, a reusable workflow or a local action, names a
full 40-digit commit SHA. Only a path in this repository needs none. The rule is
`scripts/workflow_pins.py`. Services follow the same rule for the workflows that they call
here, with the release in a comment: `@<sha> # v0.53.0`.

## Manifest diff of a service

`service-diff.yml` renders `deploy/chart` for test and prod on both sides and keeps one
comment with the difference. When `release.yaml` changes, it compares the two published
charts by digest, which is what Argo CD applies. When the chart does not render, the check
fails and names the file. A service calls it like this:

```yaml
name: service-diff
on:
  pull_request:
    branches: [main]
permissions: {}
jobs:
  manifests:
    permissions:
      contents: read
      pull-requests: write
    uses: VilnaCRM-Org/bootstrap-infrastructure/.github/workflows/service-diff.yml@<commit SHA>
```

Use `pull_request`, never `pull_request_target`: the job runs helm on files of the pull
request. A pull request of a fork gets the diff in the job summary only.

## Policy parity

The old Pulumi policy pack, now removed, had eight rules, all for AWS. The new stack has no AWS resource,
and the [pre-apply guard](ci-guardrails.md) refuses every type that is not on its list.
`tests/unit/test_policy_parity.py` proves that for each family and for IAM.

| Old rule | In the new stack |
| --- | --- |
| Required tags | Open: proposed to drop, because Contabo and Cloudflare resources have no such tags. [Owners](#owners) would replace them |
| Region allowlist | None. The region of a server is in the reviewed stack file, and a live server cannot move |
| No public S3 bucket | The guard checks the R2 buckets and refuses the AWS type |
| Encrypted storage | The AWS types are refused; R2 encrypts at rest |
| Logging | The AWS types are refused; [Observability](observability.md) |
| No IAM wildcard | IAM types are refused; GR001 for Kubernetes |
| Safe production database | The AWS types are refused; GR002 and GR003 |
| No open admin port | The guard checks the Contabo firewall |

The accepted exceptions PM-197 and PM-215 (IAM Access Analyzer) are in the
[parity matrix](../specs/issue-307-k8s-native-platform/parity-matrix.md).

## Secret rotation

[`secret-rotation.json`](registers/secret-rotation.json) has a line for each secret that a
workflow or `cluster-secrets.json` names. `clusterOnly` adds, by hand, what exists only in a
cluster or in the repository `qa-hooks`. A line has the class, the owner and two dates, never a value.

| Class | Days |
| --- | --- |
| `month-token` | 30, with a notice of 7 instead of 37 days |
| `personal-token`, `provider-token` | 90 |
| `app-key`, `cluster-key`, `signing-key` | 365 |
| `identifier` | none: an id or a login name, it changes with its key |
| `planned` | none: the secret does not exist, only a workflow that is off names it. Whoever makes it sets the real class and date in the same step |

`lastRotated: null` means that nobody has recorded the date. Then `rotateBy` counts from
the day on which the register started, so it is a deadline and not a proof of age. Many of
these secrets never expire at the provider: `rotateBy` is our own limit. If a provider sets
an earlier end, write that date.

After a rotation (how: [Cluster secrets](cluster-secrets.md)) set `lastRotated` and
`rotateBy`. `Platform Registers` runs each Monday and fails 31 to 37 days before a date, for a
`month-token` 1 to 7 days. Then
`Nightly Failure Alert` opens an issue.

## Owners

[`owners.json`](registers/owners.json) names who answers for each layer, add-on and tenant
team. The team of a tenant is in `platform/tenancy/tenants` and becomes the label
`vilna.io/team` of its namespaces. 

On the first day of a month `Platform Registers` publishes the artifact
`platform-evidence`, kept for 90 days:

- one file per layer (k3s, edge, databases, Kafka) with the results of its scheduled
  workflows in the last month. A scheduled workflow of a live layer without one success fails the run;
- what each owner requests in the clusters, and the total of the cost ledger.

## Cost delta

`Cost delta and controls` compares `pulumi/clusters/cost-ledger.json` with the base branch.
When a pull request changes `pulumi/clusters`, it gets a comment with the monthly
difference. Over the cap the check fails. The cap of the base counts too, so raise the cap
in a pull request of its own. The check knows only what the ledger lists: the unit suite compares
the number of servers with the stack files, and a new resource with another price needs its
own line. `internetEgress` is the net price of outgoing traffic in euros per month.

## Prune drill

`Prune=false,Delete=false` is only a request to Argo CD, so `scripts/platform_prune_e2e.py`
tests it with our own Argo CD on a disposable k3d cluster:

1. Argo CD creates from git every stateful object that carries both options in the prod rendering of all
   add-ons, among them the StatefulSets of Kafka and Valkey, the database cluster,
   namespaces and definitions. Two controls have no options, and one has only `Prune=false`.
2. All of them disappear from git. Argo CD must prune the two controls and keep every other object
   with the same uid.
3. The Application is deleted with all its resources. The control with only `Prune=false` must go,
   and the kept objects must stay again.

```bash
uv run python scripts/platform_prune_e2e.py
```

It needs Docker, takes a few minutes and deletes the cluster at the end. The workflow
`prune-e2e.yml` runs it when an add-on or the script changes. It is not a required check. No
operator and no database runs there, so the drill proves what Argo CD does and not what an operator
does with a volume. An object without the options is not covered: GR002 finds those.

## Open and proposed

A maintainer decides the proposals.

| Story | State |
| --- | --- |
| S36.26 | Proposed drop: the tag rule and a new policy pack for Pulumi |
| S36.27 | The [prune drill](#prune-drill) proves the options on k3d. Open: `Deny` for `vilna-stateful-delete`, which only warns now and which the owner decides, and the options on the objects with an "Open" reason |
| S36.28 | Open: each service must call `service-diff.yml` |
| S36.30 | Open: record the first Scorecard score as the baseline |
| S36.36 | PM-186 promises 90 days. Proposed: 365 days for keys whose change needs a reinstall or a new signature |
| S36.39 | Proposed drop: a cost-center label. Open: an owner label on the workloads of the add-ons |

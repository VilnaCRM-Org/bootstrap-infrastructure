# Hand-over of package 2: the log store

For package 6 of the [plan](plan.md). The branch has the add-on `platform/addons/logs`, its project, the proxy for prod, the rule
in PT017 that `gateway.enabled` is never on in prod, the tests and [the runbook](../../docs/edge-and-logs.md#turn-on-the-log-store).
**Steps 1 and 2 below are done with pull request 990, step 3 with 992, step 4 with 993, steps 5 and 6 with 994.** The digests below are
those of the first try; `platform/versions.yaml` has the right ones.

## Approved by the owner

The owner approved both exceptions on 2026-12-28, in the session that wrote this file. Steps 1 and 2 may be applied; the pull
requests still need the usual review and the merge by the owner.

1. **PT014 lets the namespace `logs` have the Pod Security level `privileged`** (step 1). The collector mounts three directories
   of the node, and also `baseline` refuses that: a server dry run on k3s 1.34 named `hostPath volumes`. Every other
   namespace stays `restricted`, and the rule accepts no second name.
2. **The collector runs as root** (step 2, `platform/addon-exemptions.yaml`). Only root may read the log files of the node. It has
   no capability, a read-only file system, no token, and writes only `/var/lib/vector-logs`.

## Steps

One pull request for each step, in this order. Each waits until the one before is in the cluster. After each patch run
`make test-platform-versions` and copy the digest that it prints. All steps were tried in this order on a copy of the tree: the
checks of the tree, the exemptions, the memory, the tenancy and the metrics, the chart tests and the unit tests of the
platform pass after each one.

| Step | From | What | Chart digest |
| --- | --- | --- | --- |
| 1 | `main` | Namespace in test, exception PT014 | `namespaces` `sha256:db6a722303ebc13c8d3733402b7cdb143839c677043dab40ef96460e680b0c6b` |
| 2 | this branch | Add-on on in test, with its pin and the exemption | `logs` `sha256:2aae2ba69ed14945260144ecf05d3adc60fdb2db77dc75f3bd94c79e7a8e9b6d` |
| 3 | `main` | Metrics and alerts in test. Restarts the operator and probably vmagent | `observability` `sha256:40d7a3a037cf020625d9872baeeeb6de9350dbb94afad7d0c57f6db4d255162f` |
| 4 | `main`, after some days in test | Namespace in prod | `namespaces` `sha256:628347f2e7720de08f581a311eccc7b34a9aee7f7d92e17beda86c377167aab6` |
| 5 | `main` | Sealed Secrets and metrics for `logs` in prod | `sealed-secrets` `sha256:5be19e5c2dc668dd238692a19a0c0567aab330a4015913cf7ad3c13687841e3a`, `observability` `sha256:db12348eacdfac735042010c93c7a65d5550e876f48eb457f9519f9a359ce2bb` |
| 6 | `main` | `values-prod.yaml` of the add-on: `enabled: true`, `proxy.enabled: true` and `proxy.encryptedPassword`, which the owner makes ([how](../../docs/edge-and-logs.md#the-proxy-of-prod)). Also the row of prod in `test_only_test_opens_the_log_store_without_a_login` | printed then |

Steps 5 and 6 are one merge, together with the switch of the gateway in prod (row G of the plan).

A digest is right only while no other pull request changes the same add-on.

### Step 1

```diff
diff --git a/docs/platform-tree.md b/docs/platform-tree.md
index 4fc0a0fa..85873896 100644
--- a/docs/platform-tree.md
+++ b/docs/platform-tree.md
@@ -191,3 +191,3 @@ targets.
 | PT013 | `platform/addons/argocd/templates/priorityclasses.yaml` does not hold exactly `vilna-platform` > `vilna-prod` > `vilna-batch` > `vilna-test` (strictly descending integer values, pinned to the reviewed 1000000, 0, -1000 and -10000), `preemptionPolicy: Never` for batch and test and `PreemptLowerPriority` otherwise, `globalDefault: false`, the `Prune=false,Delete=false` annotation and a description. `scripts/platform_tenancy.py check` (TN010) also fails when a class is above `vilna-prod` and is missing from the prod `deny-platform-priority` quota. With `check --helm <helm>` also: the set of PriorityClass objects in the rendered Argo CD chart (any env) differs from the reviewed four (same names, `value`, `preemptionPolicy`, `globalDefault`), so a class added in another template fails. |
-| PT014 | The add-on `namespaces` names a namespace that is not the directory of another add-on or in `ADDON_EXTRA_NAMESPACES`, or that is protected (`argocd`, `default`, `kube-*`) or a tenant namespace; an entry holds anything but `enabled: true\|false`; an environment adds, removes or reorders a name; the `Prune=false,Delete=false` annotation is missing; or `clusterResourceWhitelist` of `addon-namespaces` is not exactly these names. |
+| PT014 | The add-on `namespaces` names a namespace that is not the directory of another add-on or in `ADDON_EXTRA_NAMESPACES`, or that is protected (`argocd`, `default`, `kube-*`) or a tenant namespace; an entry holds anything but `enabled: true\|false`, and for `logs`, the only name in `PRIVILEGED_NAMESPACES`, also exactly `podSecurity: privileged` ([why](edge-and-logs.md#turn-on-the-log-store)); an environment adds, removes or reorders a name; the `Prune=false,Delete=false` annotation is missing; or `clusterResourceWhitelist` of `addon-namespaces` is not exactly these names. |
 | PT015 | With `check --helm <helm>`: the RBAC objects that an add-on in `RBAC_PINNED` or `ADDON_EXTRA_NAMESPACES` renders with `enabled=true` differ from `platform/rbac/<dir>.yaml` in any environment (kind, namespace, name, rules, roleRef, subjects), or it renders a Namespace or, outside its own namespace, anything but these RBAC objects and the ones that `ADDON_FOREIGN_OBJECTS` names one by one (the NetworkPolicy of `api-gateway-access`, whose spec the same file pins, and the sealed passwords of `databases` for core-service and user-service). Objects inside a `List` count, here and in PT012, PT013 and PT016, because Argo CD applies them. |
diff --git a/platform/addons/namespaces/tests/namespaces_test.yaml b/platform/addons/namespaces/tests/namespaces_test.yaml
index a0a0c775..08ad25b2 100644
--- a/platform/addons/namespaces/tests/namespaces_test.yaml
+++ b/platform/addons/namespaces/tests/namespaces_test.yaml
@@ -28,3 +28,3 @@ tests:
     asserts:
-      - hasDocuments: {count: 16}
+      - hasDocuments: {count: 17}
       - {equal: {path: metadata.name, value: argo-rollouts}, documentIndex: 0}
@@ -38,9 +38,15 @@ tests:
       - {equal: {path: metadata.name, value: kafka-test}, documentIndex: 8}
-      - {equal: {path: metadata.name, value: mail-test}, documentIndex: 9}
-      - {equal: {path: metadata.name, value: observability}, documentIndex: 10}
-      - {equal: {path: metadata.name, value: release-report}, documentIndex: 11}
-      - {equal: {path: metadata.name, value: sealed-secrets}, documentIndex: 12}
-      - {equal: {path: metadata.name, value: status-page}, documentIndex: 13}
-      - {equal: {path: metadata.name, value: uptime-page}, documentIndex: 14}
-      - {equal: {path: metadata.name, value: valkey-test}, documentIndex: 15}
+      - {equal: {path: metadata.name, value: logs}, documentIndex: 9}
+      - {equal: {path: metadata.name, value: mail-test}, documentIndex: 10}
+      - {equal: {path: metadata.name, value: observability}, documentIndex: 11}
+      - {equal: {path: metadata.name, value: release-report}, documentIndex: 12}
+      - {equal: {path: metadata.name, value: sealed-secrets}, documentIndex: 13}
+      - {equal: {path: metadata.name, value: status-page}, documentIndex: 14}
+      - {equal: {path: metadata.name, value: uptime-page}, documentIndex: 15}
+      - {equal: {path: metadata.name, value: valkey-test}, documentIndex: 16}
+  - it: only the namespace of the log collector may mount directories of the node
+    values: [../values.yaml, ../values-test.yaml]
+    documentSelector: {path: metadata.name, value: logs}
+    asserts:
+      - equal: {path: "metadata.labels[\"pod-security.kubernetes.io/enforce\"]", value: privileged}
   - it: every namespace enforces the restricted profile and is never pruned
diff --git a/platform/addons/namespaces/values-test.yaml b/platform/addons/namespaces/values-test.yaml
index 6c38d314..140d462b 100644
--- a/platform/addons/namespaces/values-test.yaml
+++ b/platform/addons/namespaces/values-test.yaml
@@ -19,2 +19,4 @@ namespaces:
     enabled: true
+  logs:
+    enabled: true
   mail-test:
diff --git a/platform/addons/namespaces/values.yaml b/platform/addons/namespaces/values.yaml
index 15cc7733..50d99a49 100644
--- a/platform/addons/namespaces/values.yaml
+++ b/platform/addons/namespaces/values.yaml
@@ -34,2 +34,7 @@ namespaces:
     enabled: false
+  # The collector mounts log directories of the node, which only this level allows
+  # (PRIVILEGED_NAMESPACES of scripts/platform_tree.py, docs/edge-and-logs.md).
+  logs:
+    enabled: false
+    podSecurity: privileged
   # Only in test: PT017 refuses it in prod (docs/backend-launch.md).
diff --git a/platform/projects/addon-namespaces.yaml b/platform/projects/addon-namespaces.yaml
index d6c2de51..576a3d19 100644
--- a/platform/projects/addon-namespaces.yaml
+++ b/platform/projects/addon-namespaces.yaml
@@ -57,2 +57,5 @@ spec:
       name: holding-page
+    - group: ''
+      kind: Namespace
+      name: logs
     - group: ''
diff --git a/platform/projects/addon-observability.yaml b/platform/projects/addon-observability.yaml
index 92c6e745..3e5512bc 100644
--- a/platform/projects/addon-observability.yaml
+++ b/platform/projects/addon-observability.yaml
@@ -40,2 +40,4 @@ spec:
       namespace: kafka-test
+    - server: https://kubernetes.default.svc
+      namespace: logs
     - server: https://kubernetes.default.svc
diff --git a/scripts/platform_tree.py b/scripts/platform_tree.py
index 4b822d26..fed9bf9d 100644
--- a/scripts/platform_tree.py
+++ b/scripts/platform_tree.py
@@ -216,2 +216,3 @@ ADDON_EXTRA_NAMESPACES: dict[str, tuple[str, ...]] = {
         "kafka-test",
+        "logs",
         "user-service",
@@ -342,2 +343,5 @@ NAMESPACES_ADDON = "namespaces"
 NAMESPACES_PROJECT = f"{ADDON_PROJECT_PREFIX}{NAMESPACES_ADDON}"
+# The only namespaces of ours with the Pod Security level `privileged`, by exact name:
+# the log collector mounts directories of the node (docs/edge-and-logs.md).
+PRIVILEGED_NAMESPACES = frozenset({"logs"})
 PROTECTED_NAMESPACES = frozenset(
@@ -1181,2 +1185,7 @@ def _namespace_names(ck: Checker) -> list[Any]:

+def _namespace_shape(name: Any) -> dict[str, str]:
+    """What an entry holds besides its switch; PRIVILEGED_NAMESPACES is reviewed."""
+    return {"podSecurity": "privileged"} if name in PRIVILEGED_NAMESPACES else {}
+
+
 def _namespace_entries_ok(entries: Any, names: Sequence[Any]) -> bool:
@@ -1188,5 +1197,5 @@ def _namespace_entries_ok(entries: Any, names: Sequence[Any]) -> bool:
             isinstance(item, dict)
-            and set(item) == {"enabled"}
-            and type(item["enabled"]) is bool
-            for item in entries.values()
+            and type(item.get("enabled")) is bool
+            and item == {"enabled": item["enabled"], **_namespace_shape(name)}
+            for name, item in entries.items()
         )
diff --git a/tests/unit/test_platform_tree.py b/tests/unit/test_platform_tree.py
index 74d6b0f4..7d10f4a2 100644
--- a/tests/unit/test_platform_tree.py
+++ b/tests/unit/test_platform_tree.py
@@ -2122,2 +2122,18 @@ def test_pt014_an_environment_only_switches_known_namespaces(

+@pytest.mark.parametrize(
+    ("entry", "allowed"),
+    [
+        ({"enabled": True, "podSecurity": "privileged"}, True),
+        ({"enabled": True}, False),
+        ({"enabled": True, "podSecurity": "baseline"}, False),
+        ({"enabled": True, "podSecurity": "privileged", "more": 1}, False),
+    ],
+)
+def test_pt014_only_the_reviewed_namespace_is_privileged(
+    entry: dict[str, Any], allowed: bool
+) -> None:
+    assert pt.PRIVILEGED_NAMESPACES == {"logs"}
+    assert pt._namespace_entries_ok({"logs": entry}, ["logs"]) is allowed
+
+
 def test_pt014_namespaces_are_never_pruned(owner: Path) -> None:
```

### Step 2

In `platform/versions.yaml`, before `cloudflared`. `adopted` is the day of the pull request.

```yaml
  logs:
    chart:
      name: logs
      source: local
      path: platform/addons/logs
      upstream: false
      version: 0.1.0
      digest: sha256:2aae2ba69ed14945260144ecf05d3adc60fdb2db77dc75f3bd94c79e7a8e9b6d
    released: 2026-11-30
    adopted: 2026-12-27
    images:
      - name: ghcr.io/vectordotdev/vector
        # renovate: datasource=docker depName=ghcr.io/vectordotdev/vector addon=logs
        tag: 0.63.0-distroless-static
        digest: sha256:44d58adfe4f30fee3e4a565c6c196a5b51f8407790e7cd2980adc666bdd997c8
      - name: quay.io/victoriametrics/victoria-logs
        # renovate: datasource=docker depName=quay.io/victoriametrics/victoria-logs addon=logs
        tag: v1.55.0
        digest: sha256:7bec543b83cbff641e4b568c6f28d8e9cd779e4eab3add9f8806c32af23ea1e1
      - name: docker.io/victoriametrics/vmauth
        # renovate: datasource=docker depName=docker.io/victoriametrics/vmauth addon=logs
        tag: v1.157.0
        digest: sha256:f2691155bd12c39153ec26439e5d1b145f3bedc326d6b4c72965b06220f1c092
```

```diff
diff --git a/.github/renovate.json b/.github/renovate.json
index ea4ea961..947c3c5d 100644
--- a/.github/renovate.json
+++ b/.github/renovate.json
@@ -187,2 +187,7 @@
     },
+    {
+      "groupName": "platform addon logs",
+      "matchDepTypes": ["logs"],
+      "matchFileNames": ["platform/versions.yaml"]
+    },
     {
diff --git a/charts/vilna-platform/licences.yaml b/charts/vilna-platform/licences.yaml
index e7dcf8c8..3c31ac0c 100644
--- a/charts/vilna-platform/licences.yaml
+++ b/charts/vilna-platform/licences.yaml
@@ -47,2 +47,5 @@ images:
   ghcr.io/cloudnative-pg/plugin-barman-cloud-sidecar: {licence: Apache-2.0 AND GPL-3.0-only, bundle: false, reason: "Databases of our own backend services; it contains Barman"}
+  ghcr.io/vectordotdev/vector: {licence: MPL-2.0, bundle: false, reason: "Log store of our own clusters"}
+  quay.io/victoriametrics/victoria-logs: {licence: Apache-2.0, bundle: false, reason: "Log store of our own clusters"}
+  docker.io/victoriametrics/vmauth: {licence: Apache-2.0, bundle: false, reason: "Log store of our own clusters"}
 # Definitions without an image.
@@ -79,2 +82,4 @@ languages:
     - docker.io/victoriametrics/vmalert-tool
+    - docker.io/victoriametrics/vmauth
+    - quay.io/victoriametrics/victoria-logs
     - ghcr.io/argoproj-labs/rollouts-plugin-trafficrouter-gatewayapi
@@ -89,2 +94,3 @@ languages:
     - ghcr.io/static-web-server/static-web-server
+    - ghcr.io/vectordotdev/vector
   C:
diff --git a/docs/platform-components.md b/docs/platform-components.md
index 30e8c41d..50f2b2b6 100644
--- a/docs/platform-components.md
+++ b/docs/platform-components.md
@@ -26,2 +26,3 @@
 | `docker.io/victoriametrics/vmalert-tool` | v1.157.0 | Apache-2.0 | no: Runs the rule tests in CI |
+| `docker.io/victoriametrics/vmauth` | v1.157.0 | Apache-2.0 | no: Log store of our own clusters |
 | `ecr-public.aws.com/docker/library/redis` | 8.6.4-alpine | RSALv2 OR SSPL-1.0 OR AGPL-3.0-only | no: Cache of our own Argo CD; Redis 8 has no permissive licence |
@@ -37,2 +38,3 @@
 | `ghcr.io/twin/gatus` | v5.38.0 | Apache-2.0 | no: Uptime page of our own domains |
+| `ghcr.io/vectordotdev/vector` | 0.63.0-distroless-static | MPL-2.0 | no: Log store of our own clusters |
 | `quay.io/argoproj/argo-rollouts` | v1.10.2 | Apache-2.0 | yes |
@@ -44,2 +46,3 @@
 | `quay.io/mittwald/kubernetes-replicator` | v2.12.6 | Apache-2.0 | yes |
+| `quay.io/victoriametrics/victoria-logs` | v1.55.0 | Apache-2.0 | no: Log store of our own clusters |
 | `registry.k8s.io/kube-state-metrics/kube-state-metrics` | v2.20.0 | Apache-2.0 | yes |
@@ -73,2 +76,3 @@ The licence is that of the program, not of every package in its image.
 | `docker.io/victoriametrics/vmalert-tool` | Go | - |
+| `docker.io/victoriametrics/vmauth` | Go | - |
 | `ecr-public.aws.com/docker/library/redis` | C | Argo CD needs a Redis and is tested with this one; only a cache on our own clusters |
@@ -84,2 +88,3 @@ The licence is that of the program, not of every package in its image.
 | `ghcr.io/twin/gatus` | Go | - |
+| `ghcr.io/vectordotdev/vector` | Rust | - |
 | `quay.io/argoproj/argo-rollouts` | Go | - |
@@ -91,2 +96,3 @@ The licence is that of the program, not of every package in its image.
 | `quay.io/mittwald/kubernetes-replicator` | Go | - |
+| `quay.io/victoriametrics/victoria-logs` | Go | - |
 | `registry.k8s.io/kube-state-metrics/kube-state-metrics` | Go | - |
diff --git a/platform/addon-exemptions.yaml b/platform/addon-exemptions.yaml
index 91c37af8..32b11621 100644
--- a/platform/addon-exemptions.yaml
+++ b/platform/addon-exemptions.yaml
@@ -41 +41,5 @@ exemptions:
     reason: The upstream manifest sets no requests, and adding them restarts the running Argo CD; open for its owner
+  - addon: logs
+    container: vector
+    rules: [non-root]
+    reason: Reads the log files of the node, which only root may; it has no capability, a read-only root and no token
diff --git a/scripts/platform_budget.py b/scripts/platform_budget.py
index 9f1dd67f..d371aca0 100644
--- a/scripts/platform_budget.py
+++ b/scripts/platform_budget.py
@@ -52,2 +52,3 @@ SHARES = {
     "kafka": 3260,
+    "logs": 390,
     "mail-test": 35,
diff --git a/scripts/platform_bundle.py b/scripts/platform_bundle.py
index 209cf94b..eb59ffd9 100644
--- a/scripts/platform_bundle.py
+++ b/scripts/platform_bundle.py
@@ -73,2 +73,3 @@ EXCLUDED = {
     "kafka": "the event bus of our own backend services",
+    "logs": "the log store of our own clusters; its collector reads files of the node",
     "release-report": "shows our own release automation what runs",
```

### Step 3

```diff
diff --git a/platform/addons/observability/tests/values/backend.yaml b/platform/addons/observability/tests/values/backend.yaml
index 96288d37..a889cd30 100644
--- a/platform/addons/observability/tests/values/backend.yaml
+++ b/platform/addons/observability/tests/values/backend.yaml
@@ -21,5 +21,6 @@ targets:
   - {namespace: api-gateway-test, ports: [9092, 8081]}
-watch: [user-service-test, core-service-test, notification-service-test, api-gateway-test]
+  - {namespace: logs, ports: [9428, 9598]}
+watch: [user-service-test, logs, core-service-test, notification-service-test, api-gateway-test]
 victoria-metrics-operator:
-  watchNamespaces: [observability, user-service-test, core-service-test, notification-service-test, api-gateway-test]
+  watchNamespaces: [observability, user-service-test, logs, core-service-test, notification-service-test, api-gateway-test]
 # These services bring their own alerts about their pods.
diff --git a/platform/addons/observability/values-test.yaml b/platform/addons/observability/values-test.yaml
index 12f7dac9..9136530c 100644
--- a/platform/addons/observability/values-test.yaml
+++ b/platform/addons/observability/values-test.yaml
@@ -23,6 +23,9 @@ targets:
     ports: [9090, 9091]
+  # Vector and the log store (docs/edge-and-logs.md).
+  - namespace: logs
+    ports: [9428, 9598]
 # The backend services (docs/backend-launch.md, "Switch on the metrics").
-watch: [user-service-test]
+watch: [user-service-test, logs]
 victoria-metrics-operator:
-  watchNamespaces: [observability, user-service-test]
+  watchNamespaces: [observability, user-service-test, logs]
 workloads: [user-service-test]
diff --git a/platform/rbac/observability.yaml b/platform/rbac/observability.yaml
index 34a45e86..42b6ad75 100644
--- a/platform/rbac/observability.yaml
+++ b/platform/rbac/observability.yaml
@@ -330,2 +330,20 @@ test: &test
 # As in test, without the targets edge and cloudflared and without the crm.
+  - apiVersion: rbac.authorization.k8s.io/v1
+    kind: Role
+    metadata: {name: observability-operator, namespace: logs}
+    rules: *operator-rules
+  - apiVersion: rbac.authorization.k8s.io/v1
+    kind: RoleBinding
+    metadata: {name: observability-operator, namespace: logs}
+    roleRef: *operator-ref
+    subjects: *operator
+  - apiVersion: rbac.authorization.k8s.io/v1
+    kind: Role
+    metadata: {name: observability-scrape, namespace: logs}
+    rules: *targets
+  - apiVersion: rbac.authorization.k8s.io/v1
+    kind: RoleBinding
+    metadata: {name: observability-scrape, namespace: logs}
+    roleRef: *targets-ref
+    subjects: *vmagent
 local:
diff --git a/tests/unit/test_platform_observability.py b/tests/unit/test_platform_observability.py
index 8bfcfdc7..bac1996d 100644
--- a/tests/unit/test_platform_observability.py
+++ b/tests/unit/test_platform_observability.py
@@ -169,3 +169,4 @@ def test_the_prepared_backend_values_keep_what_runs_and_match_the_tenants() -> N
     ports = {item["namespace"]: set(item["ports"]) for item in later["targets"]}
-    for namespace in later["watch"]:
+    # The log store is an add-on with monitors of its own, not a tenant.
+    for namespace in set(later["watch"]) - {"logs"}:
         service = namespace.removesuffix("-test")
```

### Step 4

```diff
diff --git a/platform/addons/namespaces/tests/namespaces_test.yaml b/platform/addons/namespaces/tests/namespaces_test.yaml
index 08ad25b2..5a269806 100644
--- a/platform/addons/namespaces/tests/namespaces_test.yaml
+++ b/platform/addons/namespaces/tests/namespaces_test.yaml
@@ -11,3 +11,3 @@ tests:
     asserts:
-      - hasDocuments: {count: 13}
+      - hasDocuments: {count: 14}
       - {equal: {path: metadata.name, value: argo-rollouts}, documentIndex: 0}
@@ -21,6 +21,7 @@ tests:
       - {equal: {path: metadata.name, value: kafka}, documentIndex: 8}
-      - {equal: {path: metadata.name, value: observability}, documentIndex: 9}
-      - {equal: {path: metadata.name, value: release-report}, documentIndex: 10}
-      - {equal: {path: metadata.name, value: sealed-secrets}, documentIndex: 11}
-      - {equal: {path: metadata.name, value: valkey}, documentIndex: 12}
+      - {equal: {path: metadata.name, value: logs}, documentIndex: 9}
+      - {equal: {path: metadata.name, value: observability}, documentIndex: 10}
+      - {equal: {path: metadata.name, value: release-report}, documentIndex: 11}
+      - {equal: {path: metadata.name, value: sealed-secrets}, documentIndex: 12}
+      - {equal: {path: metadata.name, value: valkey}, documentIndex: 13}
   - it: renders the enabled namespaces in test
diff --git a/platform/addons/namespaces/values-prod.yaml b/platform/addons/namespaces/values-prod.yaml
index ffa6f669..4caf8903 100644
--- a/platform/addons/namespaces/values-prod.yaml
+++ b/platform/addons/namespaces/values-prod.yaml
@@ -19,2 +19,4 @@ namespaces:
     enabled: true
+  logs:
+    enabled: true
   observability:
```

### Step 5

```diff
diff --git a/platform/addons/observability/values-prod.yaml b/platform/addons/observability/values-prod.yaml
index e6a2e102..b4b7f05b 100644
--- a/platform/addons/observability/values-prod.yaml
+++ b/platform/addons/observability/values-prod.yaml
@@ -23,6 +23,9 @@ targets:
     ports: [9090, 9091]
+  # Vector and the log store (docs/edge-and-logs.md).
+  - namespace: logs
+    ports: [9428, 9598]
 # The backend services (docs/backend-launch.md, "Switch on the metrics").
-watch: [user-service]
+watch: [user-service, logs]
 victoria-metrics-operator:
-  watchNamespaces: [observability, user-service]
+  watchNamespaces: [observability, user-service, logs]
 workloads: [user-service]
diff --git a/platform/addons/sealed-secrets/tests/sealed_secrets_test.yaml b/platform/addons/sealed-secrets/tests/sealed_secrets_test.yaml
index 758565ce..6b7eff7a 100644
--- a/platform/addons/sealed-secrets/tests/sealed_secrets_test.yaml
+++ b/platform/addons/sealed-secrets/tests/sealed_secrets_test.yaml
@@ -29,3 +29,3 @@ tests:
         documentSelector: {path: metadata.namespace, value: user-service-test, matchMany: true}
-  - it: is on in prod and unseals in eight namespaces only
+  - it: is on in prod and unseals in nine namespaces only
     values: [../values.yaml, ../values-prod.yaml]
@@ -33,3 +33,3 @@ tests:
     asserts:
-      - hasDocuments: {count: 18}
+      - hasDocuments: {count: 20}
   - it: nobody reaches the controller, and it reaches only DNS and the API server
@@ -63,3 +63,3 @@ tests:
     asserts:
-      - hasDocuments: {count: 18}
+      - hasDocuments: {count: 20}
       - matchRegex: {path: kind, pattern: '^Role(Binding)?$'}
@@ -79,4 +79,6 @@ tests:
         documentIndex: 10
+      - equal: {path: metadata.namespace, value: logs}
+        documentIndex: 12
       - equal: {path: metadata.namespace, value: user-service}
-        documentIndex: 16
+        documentIndex: 18
   - it: no namespace with routes may have a Secret, so the gateway is missing
diff --git a/platform/addons/sealed-secrets/values-prod.yaml b/platform/addons/sealed-secrets/values-prod.yaml
index 6ba0b9e5..771455d7 100644
--- a/platform/addons/sealed-secrets/values-prod.yaml
+++ b/platform/addons/sealed-secrets/values-prod.yaml
@@ -16,2 +16,3 @@ sealed-secrets:
     - valkey
+    - logs
     - core-service
diff --git a/platform/projects/addon-sealed-secrets.yaml b/platform/projects/addon-sealed-secrets.yaml
index b03bc59c..fc6b3857 100644
--- a/platform/projects/addon-sealed-secrets.yaml
+++ b/platform/projects/addon-sealed-secrets.yaml
@@ -26,2 +26,4 @@ spec:
       namespace: kafka-test
+    - server: https://kubernetes.default.svc
+      namespace: logs
     - server: https://kubernetes.default.svc
diff --git a/platform/rbac/observability.yaml b/platform/rbac/observability.yaml
index 42b6ad75..57b1f91e 100644
--- a/platform/rbac/observability.yaml
+++ b/platform/rbac/observability.yaml
@@ -472 +472,19 @@ prod:
     subjects: *kube-state-metrics
+  - apiVersion: rbac.authorization.k8s.io/v1
+    kind: Role
+    metadata: {name: observability-operator, namespace: logs}
+    rules: *operator-rules
+  - apiVersion: rbac.authorization.k8s.io/v1
+    kind: RoleBinding
+    metadata: {name: observability-operator, namespace: logs}
+    roleRef: *operator-ref
+    subjects: *operator
+  - apiVersion: rbac.authorization.k8s.io/v1
+    kind: Role
+    metadata: {name: observability-scrape, namespace: logs}
+    rules: *targets
+  - apiVersion: rbac.authorization.k8s.io/v1
+    kind: RoleBinding
+    metadata: {name: observability-scrape, namespace: logs}
+    roleRef: *targets-ref
+    subjects: *vmagent
diff --git a/platform/rbac/sealed-secrets.yaml b/platform/rbac/sealed-secrets.yaml
index a0efa422..41d9edf9 100644
--- a/platform/rbac/sealed-secrets.yaml
+++ b/platform/rbac/sealed-secrets.yaml
@@ -457 +457,30 @@ prod:
     subjects: *controller
+  - apiVersion: rbac.authorization.k8s.io/v1
+    kind: Role
+    metadata:
+      name: sealed-secrets-unseal
+      namespace: logs
+    rules:
+      - apiGroups: [bitnami.com]
+        resources: [sealedsecrets]
+        verbs: [get, list, watch]
+      - apiGroups: [bitnami.com]
+        resources: [sealedsecrets/status]
+        verbs: [update]
+      - apiGroups: ['']
+        resources: [secrets]
+        verbs: [create, get, update]
+      - apiGroups: ['']
+        resources: [events]
+        verbs: [create, patch]
+      - apiGroups: ['']
+        resources: [namespaces]
+        resourceNames: [logs]
+        verbs: [get]
+  - apiVersion: rbac.authorization.k8s.io/v1
+    kind: RoleBinding
+    metadata:
+      name: sealed-secrets-unseal
+      namespace: logs
+    roleRef: *unseal-ref
+    subjects: *controller
diff --git a/scripts/platform_tree.py b/scripts/platform_tree.py
index ec1175b0..9ecfd19c 100644
--- a/scripts/platform_tree.py
+++ b/scripts/platform_tree.py
@@ -233,2 +233,3 @@ ADDON_EXTRA_NAMESPACES: dict[str, tuple[str, ...]] = {
         "kafka-test",
+        "logs",
         "observability",
```

## For `docs/backend-launch.md`

- "The log store", first paragraph: "The gateway prints its decisions, the collector stores them, and `iam-control` reads them;
  without the store it does not become ready. In test the address is `http://victoria-logs.logs.svc:9428`, in prod
  `http://victoria-logs-gateway.logs.svc:9428`, the proxy with a login." Nothing pushes any more.
- The same section: "The proxy does not exist yet" becomes "The proxy is part of the add-on and off until the owner has sealed its
  password." The policy of the store still never names `api-gateway` in prod.
- "What is missing for test" becomes the steps 1 to 3 above.
- The row "Log store at" in the table: add the address of prod.

## For the other packages

- **api-gateway-service, prod values:** `accessLog.queryUrl` is `http://victoria-logs-gateway.logs.svc:9428`, and
  `accessLog.queryLogin` has the user `iam-control` and the Secret `iam-control-log-store`.
- **api-gateway-service, `tests/k3d/collector.yaml`:** copy `container_lines` of `platform/addons/logs/files/collect.yaml` again. The
  collector now keeps `decision_id`, `route_id`, `status` and `count`.
- **`platform/addons/api-gateway-secrets`:** a Secret `iam-control-log-store` with the key `password` and the reader `iam-control`,
  for prod only. In test there is no login. Done with the platform parts of prod.

## What was proven, and what not

- The security review passed; its four small findings are fixed. After it the tests of this chart got stricter, because
  `notMatchRegexRaw` of helm-unittest never fails on a YAML template. `platform/addons/observability` and `charts/restore-drill` still
  use it, so those checks prove nothing.
- On k3s 1.34.13 in k3d, with the pinned images, the namespaces and network policies of this repository and stand-ins for the
  programs of the gateway. **Test form:** the query of `iam-control` finds its lines; another pod, and `iam-control` of the
  other namespace, get no connection. **Prod form:** with the login the same query finds the lines of `api-gateway`, a query for
  everything returns only the container `iam-gateway`, without or with a wrong login the answer is 401, other addresses are
  refused, and `iam-control` cannot reach the store itself.
- Against the two images alone: subqueries, joins, unions, stream context and added filters show no line of another program.
- Not proven: the real `iam-control`, Sealed Secrets with the password (the test used a made-up Secret), Argo CD, a real cluster.

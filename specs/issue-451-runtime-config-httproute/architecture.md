# S7.8 (#451): runtime-config init container and `HTTPRoute`

Story: `specs/issue-307-k8s-native-platform/epics.md` S7.8, traces FR-41.
Answers open item OQ-1 of epic E19 (website). Chart: `charts/vilna-service`.

## Requirements

- FR-1 (AC1): web values render an init container that writes into an
  `emptyDir`; every container keeps `readOnlyRootFilesystem: true`.
- FR-2 (AC2): an `HTTPRoute` whose backend does not resolve to a Service port
  of the same render fails the render test.
- FR-3 (AC3, OQ-1): an `HTTPRoute` response-header filter (the test
  `X-Robots-Tag: noindex, nofollow`) renders; a test fails when the chart
  cannot express it.
- FR-4 (OQ-1): probe paths can be overridden per probe (already in S7.2;
  this story adds a web-profile test that proves it).
- NFR-1: backward compatible. Both features default to off; existing values
  render byte-identical objects except the `helm.sh/chart` label.
- NFR-2: strict schema (`additionalProperties: false`) for every new object.
- NFR-3: kubeconform validates the `HTTPRoute` against the pinned Gateway API
  v1.7.0 standard-channel CRD (vendored, sha256-checked), as for the Rollout.
- NFR-4: no cloud, cluster or registry dependency in the checks.

## Decisions

- D1 One digest. The init container runs the main `image` (repository and
  digest); there is no second image key. The website S19.1 seam
  (`scripts/render-runtime-config.mjs <source> <target>`) runs from the same
  image, so a separate image would break "one digest runs everywhere".
- D2 The chart owns the volume, not the command. `runtimeConfig.command` is
  required when enabled; the chart sets `RUNTIME_CONFIG_TARGET_DIR` to
  `runtimeConfig.mountPath` and rejects a user `env` key of that name. The
  init container mounts the `emptyDir` read-write; the main container mounts
  it read-only at the same path. Both keep `/tmp` as before.
- D3 Runtime values go in `runtimeConfig.env` (a string map, rendered sorted)
  and reach only the init container. `config` (ConfigMap) still reaches both
  through `envFrom`, and its checksum annotation already rolls pods.
- D4 The `HTTPRoute` backend is always this chart's Service. A rule names a
  `ports[]` entry by `port`; the template resolves the Service port number.
  Rule VS10 fails a port name that is not a TCP `ports[]` entry. The
  render-check LC011 independently proves every `HTTPRoute` backendRef in a
  rendered fixture resolves to a Service and port of the same render.
- D5 Filters are typed, not free-form: `requestHeaders` and `responseHeaders`
  each take `set`, `add` (lists of `{name, value}`) and `remove` (names), with
  Gateway API limits (16 items each, header-name pattern). Free-form filter
  YAML would bypass the strict schema. Redirects and URL rewrites stay with
  the static web server (S19.3) and are out of scope.
- D6 No traffic-router plugin wiring. The Rollout canary stays
  replica-weighted; the route targets the one Service. The Argo Rollouts
  Gateway API plugin is a later story.
- D7 Chart version 0.3.0 (minor, additive). #807 merged first with 0.2.0
  (priorityClassName), so this change takes 0.3.0.
- D8 Cluster smoke. `scripts/platform_chart_smoke.py` runs after the tenancy
  phase of the Platform CI disposable-cluster e2e (`make test-platform-cluster`,
  k3d and kind). It renders the consumer with `values/valid/web.yaml` through
  the pinned helm, applies the sha256-checked vendored HTTPRoute CRD, waits
  for Established and server-dry-runs the rendered HTTPRoute (the admitted
  spec must keep every rendered field); a copy with two identical parentRefs
  must be rejected by the CRD's CEL rule. It then runs the rendered pod
  template as a Pod in a Pod Security `restricted` namespace; only images and
  commands change (the pinned `build_images.netpol-probe` alpine), plus
  `runAsUser: 65534` (the image defaults to root), `restartPolicy: Never` and
  no `serviceAccountName`. The init container must exit 0, the main container
  must read the file, and writes to the mount and to `/` must fail with EROFS.
  Evidence: `.artifacts/platform-tree/<run>/chart-smoke.txt`, uploaded as
  `platform-chart-smoke-<cluster>`. Routing through a real Gateway (the
  `X-Robots-Tag` header on a response) stays with S19.5/S19.6 on rehearsal-1,
  because `platform/` has no Gateway yet.

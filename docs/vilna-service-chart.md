# vilna-service library chart

`charts/vilna-service` is a Helm library chart. It holds the Kubernetes objects
that every VilnaCRM service needs, so each service chart stays thin. A service
chart only supplies values and one include line. Today the library renders one
object, a ServiceAccount. Later stories add more components.

The library has no cloud, cluster or registry dependency. Everything here runs
locally.

## The `vilna-service:` values key

A service chart sets all library values under one top-level key,
`vilna-service`. Helm names a dependency's values subtree after the dependency.
This gives three guarantees:

- Helm validates that subtree against `charts/vilna-service/values.schema.json`
  on every `template`, `lint`, `install` and `helm unittest` run. A wrong value
  fails before any object is rendered.
- Helm merges the library `values.yaml` defaults into the subtree. The service
  only sets what differs.
- Helm adds `global`. The schema allows it, so the schema stays strict
  everywhere else.

The root, `image` and `serviceAccount` use `additionalProperties: false`; the
maps `commonLabels` and `serviceAccount.annotations` constrain their keys and
values instead, and `global` is free-form. A typo such as
`replica` fails and names the key.

## Schema contract

| Key | Type | Required | Rule |
| --- | --- | --- | --- |
| `name` | string | yes | `^[a-z]([-a-z0-9]{0,61}[a-z0-9])?$` |
| `image` | object | yes | No other keys allowed. |
| `image.repository` | string | yes | Registry path with no tag, for example `ghcr.io/vilnacrm-org/website`. |
| `image.digest` | string | yes | `^sha256:[0-9a-f]{64}$` |
| `image.tag` | string | no | `^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$` |
| `commonLabels` | object | no | Keys are qualified names: an optional lower-case DNS-1123 subdomain prefix (dot-separated segments of at most 63 characters, at most 253 in total) and `/`, then a name of at most 63 characters. Values are valid label values (at most 63 characters). |
| `serviceAccount` | object | no | `create` is a boolean (default `true`). `annotations` is a map of strings; its keys follow the same qualified-name rule as `commonLabels` keys. |
| `global` | object | no | Injected by Helm. |

The exact patterns live in `values.schema.json`. A key that a template uses must
exist in the schema.

`commonLabels` cannot override the standard labels
(`app.kubernetes.io/name`, `app.kubernetes.io/instance`,
`app.kubernetes.io/managed-by`, `app.kubernetes.io/part-of` and
`helm.sh/chart`): a `commonLabels` entry with one of those keys is ignored.

A null `serviceAccount` means the defaults. The ServiceAccount name, namespace
and the name and instance label values render as quoted strings, so a name such
as `true` stays a string. The `helm.sh/chart` label is `<chart>-<version>` with
`+` replaced by `_`, cut to 63 characters, with every trailing `-`, `.` or `_`
removed.

## Write a thin service chart

Put the service chart two directories below the checkout root, next to the
library, for example `services/website/`. The `file://` path below is relative
to the service chart directory, so it then resolves to `charts/vilna-service`.

`Chart.yaml`:

```yaml
apiVersion: v2
name: website
type: application
version: 0.1.0
appVersion: "0.1.0"
dependencies:
  - name: vilna-service
    version: 0.1.0
    repository: file://../../charts/vilna-service
```

`templates/all.yaml` holds exactly one line and nothing else:

```yaml
{{ include "vilna-service.all" . }}
```

`values.yaml`:

```yaml
vilna-service:
  name: website
  image:
    repository: ghcr.io/vilnacrm-org/website
    digest: sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
```

A `dependencies` entry does not fill the service chart's `charts/` directory.
Build the dependency before the first render and after every library change:

```bash
helm dependency build services/website
helm template website services/website
```

The helper checks the one-line rule for the test consumer (rule LC005).

## Add a component

1. Add `templates/_<component>.tpl` in the library. Define
   `vilna-service.<component>`. It receives `(dict "root" . "v" <values>)`. It
   returns an empty string or one YAML document.
2. Add the template name to the `list` in `templates/_all.tpl`. The list order
   is the render order.
3. Add every new values key to `values.schema.json`, with a type and a pattern or
   enum where one fits. Add a default to `values.yaml` if one makes sense.
4. Add a helm-unittest suite in `tests/charts/vilna-service-consumer/tests/`.
5. Add fixtures in `tests/charts/vilna-service-consumer/values/valid/` and
   `values/invalid/`. Every invalid fixture starts with the line
   `# expect-error: <text>`. The text must appear in Helm's error.

S7.2 extends the existing ServiceAccount component. It does not add a second
one. S7.2 also owns the selector-labels subset check (T8): it must test, through
the Rollout selector, that `selectorLabels` is a subset of `labels`.

### Notes for later stories

- A pod-level `automountServiceAccountToken` must not override `false` from the
  ServiceAccount. Add a helm-unittest case when a pod template exists.
- `serviceAccount.annotations` values are any string. The cluster-side trust
  policy stays the real control, not this schema.

## Run the checks

```bash
make test-library-chart
```

Do not run `helm unittest tests/charts/...` by hand. The consumer's
`file://` dependency path is not resolved in the repository, and no
`Chart.lock` is committed. The helper builds a staged copy: the consumer plus
an unpacked copy of the library under `charts/vilna-service`, without the
library's `ci/` directory. Helm renders from that copy only.

`make test-library-chart` runs in the `charts` Compose service. That service
mounts only what the check reads, read-only: `pyproject.toml`, `uv.lock`,
`scripts/`, `platform/`, `charts/` and `tests/charts/`, plus the output
directory `.artifacts/platform-library-chart`. `.env`, `~/.aws`, `.git` and
every other checkout-local file stay out of the container, and it gets no cloud
variables. Only that default output directory is mounted, so a run in this
service with another `--output-dir` loses its report when the container exits.
Its Compose profile keeps it out of `make start`. The helper locks
the output directory, so a second run on the same directory fails with exit
code 3. LC007 checks exactly the renders that LC006 wrote in this run, and it
fails when one of them is missing.

The helper downloads the pinned tools and checks their sha256 before it
extracts them. It needs network access to `github.com` and `get.helm.sh`. Helm
runs with its cache, config, data and plugin directories inside the output
directory. It uses a closed environment and no shell. kubeconform gets only
`PATH`, `HOME` and, when set, the proxy and CA variables (`HTTPS_PROXY`,
`HTTP_PROXY`, `NO_PROXY` in upper and lower case, `SSL_CERT_FILE`,
`SSL_CERT_DIR`) it needs to fetch
schemas.

Before it installs anything, the helper deletes `tools/`, `helm-home/`, `work/`,
`render/` and `kubeconform-cache/` in the output directory and recreates the
ones it needs, so stale or planted files, including cached schemas, cannot
survive. It refuses a symlink at any of those paths, and it
refuses symlinks anywhere in the consumer or library source trees (exit 3). The
output directory must not be the repository root, one of its ancestors, or
inside the library or consumer chart (exit 2). An unreadable or non-UTF-8 file that the
helper reads itself (`templates/all.yaml` and the invalid fixtures) is a tool
error (exit 3) with `report.json` written, never a traceback. Helm parses the
other chart files, such as `Chart.yaml`, so a problem there is a lint or render
finding (exit 1).
The `platformCommand` check matches `os` and `arch` without regard to case, as
Helm does. Tool-derived text in findings and `report.json` has control characters
removed and a leading `::` defused, so it cannot become a GitHub workflow
command.

The unit tests of the helper (`tests/unit/test_platform_library_chart.py`) run
without network or binaries.

### Pins

`platform/versions.yaml` pins `helm` 3.22.1, `kubeconform` 0.8.0 and
`helm-unittest` 1.3.0. The same file holds the Kubernetes version and the
schema location that kubeconform uses. See
[platform-versions.md](platform-versions.md) for how pins are refreshed. When a
pin bump changes Helm's error text, update the `# expect-error:` header of the
affected fixture in the same pull request.

### Outputs

Everything goes to `.artifacts/platform-library-chart/`:

| Path | Content |
| --- | --- |
| `report.json` | `checks` (one entry per rule), `findings`, `error`, `exit_code`. |
| `render/<fixture>.yaml` | Rendered output of each valid fixture. |
| `work/consumer` | The staged consumer. It is rebuilt on every run. |
| `tools/` | Pinned `helm`, `kubeconform` and the `helm-unittest` plugin. |
| `helm-home/` | Isolated Helm cache, config and data. |

The `Platform Library Chart` workflow runs the same target on pull requests and
on pushes to `main`. It uploads `report.json` as an artifact.

### Rules

Each finding prints one line: `LC0nn <file>: <message>`. The helper keeps going
after a finding, except when a tool fails. A tool, usage or file-system error
stops the run and prints `error: LC0nn <path>: <message>`, naming the active
check and its source path (for LC007, the real `render/` directory under
`--output-dir`). It exits 3, or 2 for a usage error.

| Rule | Check |
| --- | --- |
| LC001 | Install the pinned tools. A download, checksum or plugin version error exits 3. |
| LC002 | Rebuild the staged consumer. Staging never leaves files from an earlier run. |
| LC003 | `helm lint --strict` on the library with `charts/vilna-service/ci/lint-values.yaml`. |
| LC004 | `helm lint --strict` on the staged consumer with `values/valid/minimal.yaml`. |
| LC005 | The consumer `templates/` holds only `all.yaml`, with the one include line. |
| LC006 | `helm template` succeeds for each `values/valid/*.yaml`. Any other file in `values/valid/`, such as `*.yml`, is a finding. |
| LC007 | `kubeconform -strict -summary` passes on every render that LC006 wrote in this run (a missing render is a finding), with the pinned Kubernetes version and schemas. The finding names the failing render file when kubeconform reports exactly one, otherwise the render directory. |
| LC008 | Each `values/invalid/*.yaml` has the header, fails to render, and its error contains the header text. Any other file in `values/invalid/` is a finding. |
| LC009 | `helm unittest` passes on the staged consumer. |

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | All checks passed. |
| 1 | At least one finding. |
| 2 | Usage error, such as a missing argument or a repository root without the chart. |
| 3 | A tool failed: download, checksum, staging, timeout or a binary that cannot run. |

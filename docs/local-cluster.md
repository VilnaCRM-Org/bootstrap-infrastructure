# Local development cluster

One command starts the platform on your computer: k3d with a local registry, Argo CD, the
edge, the admission policies and the tenancy of test, then the website and the CRM. It uses
the charts and the pins of `platform/`. It needs no cloud account, no token and no AWS
variable.

The same script installs the chart of a service pull request into a throwaway cluster on
GitHub, see [Service pull requests](#service-pull-requests).

## Start

You need Docker, git, make and [uv](https://docs.astral.sh/uv/). On Linux the script
downloads the pinned `helm`, `kubectl` and `k3d` into `.artifacts/`. On macOS and in other
systems install these three yourself. A missing program is named, and nothing starts.

```bash
make stack-up
```

| Address | What answers |
| --- | --- |
| `http://website.localhost` | The website, from `../website`, or its released image without a checkout |
| `http://crm.localhost` | The CRM, built from `../crm`; without that checkout it is skipped with a note |
| `http://api.localhost` | A stand-in for the API gateway with seed data, until the image of the gateway is published |

Browsers send every `*.localhost` name to your own computer. If another program does not,
add the name to `/etc/hosts`.

| Command | What it does |
| --- | --- |
| `make stack-up SERVICES=crm` | Starts one service, or several with commas |
| `make stack-up HTTP_PORT=8080` | Uses another port when 80 is taken; the cluster keeps it until `make stack-down` |
| `make stack-tilt` | Starts Tilt, which builds and installs a service again when its checkout changes |
| `make stack-test` | Checks the hosts, the seed data and the rule for Secrets |
| `make stack-password` | Shows the generated sign-in of the demo user |
| `make stack-logs SERVICE=crm` | Shows the logs of a service, or of `api` |
| `make stack-stop` | Stops the cluster and keeps images and data; `make stack-up` continues |
| `make stack-down` | Deletes the cluster, its registry and its data |

Every command except `make stack-tilt` ends with one line of JSON. The script ends with code 1 when something did not
work, 2 when something is missing on your computer, and 3 when a tool failed. `make` itself
ends with 2 for each of them; its message shows the code of the script.

All ports listen on `127.0.0.1` only. The kubeconfig is
`.artifacts/local-cluster/vilna-local/kubeconfig`; `~/.kube/config` stays as it is.

## Computer and times

Measured on 2026-12-24 in a Linux container with 4 CPUs and 15 GB of memory, with the images
in a cache beside the cluster:

| Case | Time | Memory of the cluster |
| --- | --- | --- |
| New cluster with the website and the CRM | 2 min 20 s: cluster 17 s, platform 94 s, API 4 s, website 8 s, CRM 16 s | 2.3 GiB |
| The same cluster again after `make stack-stop` | 1 min 2 s | 1.7 GiB |
| New cluster with the website, databases, Kafka, Valkey and flags | 2 min 58 s: cluster 18 s, platform 143 s, API 3 s, website 14 s | 3.2 GiB |

With other work on the same 4 CPUs, a second cluster for example, the first case took up to
3 min 17 s. The third row is from a copy with the open changes that add these four add-ons; until they
are merged, the script skips them. The CRM image was in the build cache of Docker, and the
website came from its release. A first build adds about 42 s for the CRM and 2 min 20 s for
the website, without the download of their base images. The build of the website needs up to
2.4 GiB more memory while it runs.

The minimum is a computer with 4 CPUs, 8 GB of memory of which Docker gets 6 GB, and 20 GB of
free disk. That is the default set with a build of the website (4.7 GiB) and some room; no
such computer was tried. With the data tier take 16 GB. A laptop with 16 GB runs everything,
so the default set of services is not made smaller for memory. The add-ons of the data tier
stay off by default, because no service uses them yet.

A first start also downloads the images: about 1 GB with the data tier, and those of k3d and
of the builds. On a slow line that decides the time.
The limit of S10.4 is 15 minutes with a warm cache.

## Differences from test

| Part | Test | Local |
| --- | --- | --- |
| Charts, versions, digests | `platform/versions.yaml` | The same file; an overlay that names an image or a version fails a unit test |
| Replicas | As in the values of test | One of each |
| Source of Argo CD | GitHub | A snapshot of your working copy, served inside the cluster |
| Edge | Cloudflare tunnel, HTTPS | A port on `127.0.0.1`, HTTP |
| Canary | Steps that metrics judge | One step, no analysis |
| Observability, cert-manager, tunnel | On | Off |
| Images of the services | From GHCR, signed | From the local registry, by digest |

The overlays are in `local/platform/`. The script merges them into the snapshot only, so
nothing under `platform/` changes for test, prod or the end-to-end tests.

## Services

`local/services.yaml` lists the services with the path of their checkouts. The website and
the CRM are on. `user-service`, `api-gateway`, `notification-service` and `core-service` are
off until their images and charts are published. A checkout with a `deploy/Tiltfile` adds
that file to the root `Tiltfile`, for example a button for its tests; the service itself is
already there. Tilt runs that file as your user, like every other script of a checkout. To
turn a service on:

1. Its repository has `deploy/chart` and a `Dockerfile`.
2. It has an entry in `platform/tenancy/tenants` ([Platform tenancy](platform-tenancy.md)).
   Without it there is no namespace and no Argo CD project, and the script says so.
3. Set `enabled: true`.

The CRM has no chart yet. Until it has one, `local/charts/crm` and `local/images/crm` stand
in: the image adds what the platform asks for, a user with a number and port 8080. Delete
both and the two keys in `local/services.yaml` when the CRM brings its own.

Argo Rollouts has one controller per service in test and prod. A service without one gets it
from the script, with the same chart and with exactly one entry in the admission policies of
the snapshot.

The chart of the website accepts only the hosts of test and prod. The script adds the local
host to the schema of its copy.

## Databases, Kafka, Valkey and flags

```bash
make stack-up WITH=databases,kafka,valkey,flags
```

These are the add-ons of `platform/addons`, with one instance each. An add-on that your
checkout does not have yet is skipped with a note. A service that lists one under `needs`
turns it on by itself. The cluster remembers the choice until `make stack-down`.

| Add-on | Namespace | Generated Secrets |
| --- | --- | --- |
| `databases` | `databases` | A sealing key, and one `<name>-login` per database; backups are off |
| `kafka` | `kafka-test` | `kafka-tls`, `kafka-admin` |
| `valkey` | `valkey-test` | `valkey-tls`, `valkey-acl` and `valkey-passwords` with the passwords in clear |
| `flags` | `flags` | None; the flags come from the chart |

The databases are empty. Their tables and test data come from the migrations of the services.

## Secrets

Every key and password is generated on your computer and goes into the cluster only. The
script never writes one in clear to disk or to its output, except for `make stack-password`. The
Secrets that it creates have the label `vilna.io/dev-secret: "true"`. The controller of
Sealed Secrets makes the `<name>-login` ones, and they have no such label.

A chart of a checkout may hold no symlink, and its dependencies must come from
`oci://ghcr.io/vilnacrm-org/`, so it cannot read other files of your computer.

A chart of a service must not bring a Secret with data. Argo CD is refused when it tries to
write one into the namespace of a service (`local/cluster/dev-secrets.yaml`).

`make stack-check` reads the files under `local/` and the `Tiltfile` and fails when one of
them names an AWS host, an ARN, an AWS variable or a key. The unit tests run it for every
pull request. The script also removes every `AWS_*` variable before it starts a program.

## Service pull requests

`.github/workflows/service-install.yml` installs a service pull request into a k3d cluster of
its own: it builds the image, installs the chart with its hook Jobs through Argo CD, with the
real project and admission policies, and deletes the cluster. A hook Job that fails, a Secret
with data or an object that the project forbids fails the check before the merge.

A service calls it like this:

```yaml
name: Install
on:
  pull_request:
permissions: {}
concurrency:
  group: install-${{ github.event.pull_request.number }}
  cancel-in-progress: true
jobs:
  install:
    permissions:
      contents: read
    uses: VilnaCRM-Org/bootstrap-infrastructure/.github/workflows/service-install.yml@<full SHA>
    with:
      service: website
```

It runs code of the pull request, so it takes no secret, its token only reads, and it refuses
`pull_request_target`. A hook that runs after the installation counts too. The service needs its entries in `local/services.yaml` and in the
tenancy catalog. A service behind the edge may have no Job at all, see
[Platform tenancy](platform-tenancy.md).

To run the same on your computer:

```bash
make stack-install SERVICE=crm STACK_NAME=pr HTTP_PORT=8090 REGISTRY_PORT=5113
```

## Tests

- Unit tests: `tests/unit/test_platform_local*.py`, part of `make test-platform-tree`.
- `local-cluster.yml` runs `tests/e2e/local_cluster_e2e.py` on a clean GitHub runner: a full
  start, Tilt with a test service, and three installs that must fail. It is informational and
  runs only when a file that it uses changes, `platform/` included.

## When something does not work

- **`port 80 is in use`**: `make stack-up HTTP_PORT=8080`.
- **`not Synced and Healthy`**: the line names the Application and the reason. Often a chart
  asks for something that the project of the service forbids. On a slow line the images may
  need more than the 10 minutes of a wait: start again, because loaded images stay, or give
  the wait more seconds with `make stack-up TIMEOUT=1800`.
- **A pod does not start**: `make stack-logs SERVICE=<name>`. The script also prints pods and
  events of a service that did not start.
- **Anything else**: `make stack-down`, then `make stack-up`. This deletes local data.

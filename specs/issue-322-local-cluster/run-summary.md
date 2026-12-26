# Run summary: E10 (#322) and S36.32, local cluster

Plan source: `specs/issue-307-k8s-native-platform/epics.md`, S10.1 to S10.5 and S36.32. The
guide is `docs/local-cluster.md`; this file keeps the decisions and the evidence.

## Stories

| Story | Where | Proof |
| --- | --- | --- |
| S10.1 | `local/k3d/cluster.yaml`, `make stack-up` | `local-cluster.yml`, job `start` |
| S10.2 | `local/platform/`, `scripts/platform_local_data.py` | Pin test in `test_platform_local_config.py`; jobs `faults` and `backends` |
| S10.3 | `Tiltfile`, `local/services.yaml` | Job `tilt` with a present and a missing checkout |
| S10.4 | `local/api/`, hosts under `*.localhost` | Measurements in the guide; job `backends` |
| S10.5 | `make stack-check` | Unit tests; no job has a credential |
| S36.32 | `.github/workflows/service-install.yml` | Jobs `faults` and `service-install` |

## Decisions

| Decision | Reason |
| --- | --- |
| The script reuses `platform_tree.py` (bootstrap, probes, signals) | One mechanism for the end-to-end tests, the local cluster and service pull requests |
| Argo CD reads a snapshot from a git server in the cluster | The working copy is tested, without a token and without a push |
| Overlays are merged into the snapshot only | Test, prod and the end-to-end tests keep their files; an overlay may not name an image or a version |
| Tilt calls the script instead of building images itself | Tilt puts a tag into the manifests; the admission policies accept only a digest |
| The root `Tiltfile` includes `deploy/Tiltfile` of a checkout; the resource of the service comes from `local/services.yaml` | A service starts before it has a fragment, and a fragment holds only what the service adds |
| A service counts as installed when the sync of its own commit, with every hook, succeeded; the script starts that sync when Argo CD does not | A hook after the installation runs when the pods are already healthy, and a change of a hook alone starts no sync |
| The script also reads each hook Job of that sync from the cluster | Argo CD 3.6.3 can take the result of the Job of the sync before, which has the same name, from its cache. It then calls a sync successful whose Job fails; seen in the first run on GitHub and in 1 of 4 local tries |
| A chart of a checkout has no symlink, and its dependencies come from the registry of the organisation | A chart can then read nothing outside its own directory |
| The snapshot is built beside the served repository and moved there when it is complete | A service that is refused changes nothing |
| Images keep their GHCR name and come from the local registry first | The policies about image names stay switched on |
| `api.localhost` is a small stand-in with seed data | The image of the gateway is not published |
| The CRM uses its own chart and image | It publishes both since 2026-12-25; the stand-ins of this change are deleted |
| The refusal of a Secret with data is the policy `vilna-tenancy-secrets` of the platform | It is on `main` now and equals the local copy, which is deleted |
| The script creates the `<name>-login` Secrets with the label and without a password | Sealed Secrets keeps what is there when two annotations ask for it, so the add-on (pull request 905) needs no change |
| A switch of a backend is tested with a stand-in checkout, not with a stand-in in `local/` | A developer never sees a service that is not the real one |
| The copy of a database password for a migration is made only where both add-ons may write | The script then works before and after pull requests 905 and 910 |
| When Argo CD itself does not start, the script prints its pods and events, as it does for a service | On GitHub two of five clusters once waited 10 minutes for Redis of Argo CD, and the log did not say why |
| The local cluster asks `mirror.gcr.io` and Docker Hub for the image of Redis before the public registry of AWS | With the line above the next failure named its cause: that registry answered 429, too many requests, to the GitHub runner. The digest is the same, and test and prod do not change |
| `make stack-test` checks the running cluster | A developer keeps the cluster; the run on a cluster of its own is `tests/e2e/local_cluster_e2e.py` and `make stack-install` |
| The data add-ons are off by default | No service that is on uses them |
| With the flag relay on, the snapshot sets `shared: true` for the network class `flags` | The relay has one namespace on each cluster; test takes the same step when it turns the relay on. The first run with stand-ins showed that a service cannot reach the relay without it |
| The name of an image comes from `repository()` of `platform_services.py`, once it exists | Pull request 910 names the image of the gateway `api-gateway-service`, and the policy then refuses the old name; the run with stand-ins showed it |
| `service-install.yml` takes its scripts from `main`, not from the caller | A service pull request cannot change the check; a caller pins the workflow by SHA |
| A local deployment is tried twice, not five times | A developer sees a broken hook after seconds, and a corrected deployment does not wait for the failed one |

## Limits

- The databases start empty; services bring migrations and test data.
- A service without an entry in the tenancy catalog cannot start.
- The stand-in for the gateway answers only the two operations that the website and the CRM send.
- FR-55 asks for the whole product. Until the images of the four backends are published, a
  default start holds the website, the CRM and the stand-in for the API. The four switches are
  tested with stand-ins, together with the data tier. Each backend is turned on by its own
  epic; S16.13 and user-service replace the stand-in for the API, and S10.4 is measured again
  then, because the real services need more than the stand-ins.
- FR-86 and FR-88 are met here only for S36.32. The previews of frontend pull requests
  (S36.20) need the test cluster, and the other stories of both belong to other changes.

## Evidence

Run on 2026-12-24 and 2026-12-25 in a Linux container with 4 CPUs and 15 GB of memory. The
images came through a cache beside the cluster, because the network of that container needs
one. "After" is a copy with pull requests 902, 905, 910 and 924 merged in; the conflicts of
their shared lists were resolved in that copy only.

| Run | Result |
| --- | --- |
| `local_cluster_e2e.py backends` on this branch | Passed; all six services in 220 s, and in 245 s in a second run, with 2.9 GiB, the data tier skipped with a note |
| `local_cluster_e2e.py backends`, after | Passed; all six services and the data tier in 253 s with 3.8 GiB, and in 283 s with 4.0 GiB in a second run. Every service with `needs` opened a connection to each of its stores and to the flag relay, and the login Secrets kept their label |
| `local_cluster_e2e.py start website crm` | Passed, both built from their checkouts |
| `local_cluster_e2e.py tilt` | Passed; the fragment of the test service was included, and a change of its hook alone was run |
| `local_cluster_e2e.py faults` | Passed; a hook before and one after the installation, and a Secret with data |
| `install` of the test service with a working hook | Passed; the cluster was deleted |

Not run: macOS, and a computer with 8 GB.

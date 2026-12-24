# Run summary: E10 (#322) and S36.32, local cluster

Plan source: `specs/issue-307-k8s-native-platform/epics.md`, S10.1 to S10.5 and S36.32. The
guide is `docs/local-cluster.md`; this file keeps the decisions and the evidence.

## Stories

| Story | Where | Proof |
| --- | --- | --- |
| S10.1 | `local/k3d/cluster.yaml`, `make stack-up` | `local-cluster.yml`, job `start` |
| S10.2 | `local/platform/`, `local/cluster/dev-secrets.yaml` | Pin test in `test_platform_local_config.py`; job `faults` |
| S10.3 | `Tiltfile`, `local/services.yaml` | Job `tilt` with a present and a missing checkout |
| S10.4 | `local/api/`, hosts under `*.localhost` | Measurements in the guide |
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
| A stand-in chart and image wrapper for the CRM | The CRM has no `deploy/chart` and its image needs root |
| `make stack-test` checks the running cluster | A developer keeps the cluster; the run on a cluster of its own is `tests/e2e/local_cluster_e2e.py` and `make stack-install` |
| The data add-ons are off by default | No service uses them yet |
| `service-install.yml` takes its scripts from `main`, not from the caller | A service pull request cannot change the check; a caller pins the workflow by SHA |
| A local deployment is tried twice, not five times | A developer sees a broken hook after seconds, and a corrected deployment does not wait for the failed one |

## Limits

- The `<name>-login` Secrets of the databases come from the controller of Sealed Secrets and
  lack the label `vilna.io/dev-secret`. The template of the add-on (pull request 905) can add it.
- The databases start empty; services bring migrations and test data.
- A service without an entry in the tenancy catalog cannot start.
- The stand-in for the gateway answers only the two operations that the website and the CRM send.
- FR-55 asks for the whole product. Until the images of the four backends are published, the
  start holds the website, the CRM and the stand-in. The task for this change set that order:
  website and CRM first, the backends as entries that are switched off. Each backend is turned
  on by its own epic; the stories that bring the gateway to the local cluster (S16.13) and
  user-service replace the stand-in, and S10.4 is measured again then.

## Evidence

Run on 2026-12-24 in a Linux container with 4 CPUs and 15 GB of memory. The images came
through a cache beside the cluster, because the network of that container needs one.

| Run | Result |
| --- | --- |
| `local_cluster_e2e.py start website crm` | Passed with the released website (new cluster 140 s, again after a stop 62 s) and with one built from its checkout |
| `local_cluster_e2e.py tilt` | Passed; the fragment of the test service was included, and a change of its hook alone was run |
| `install` of the test service with a working hook | Passed; the cluster was deleted |
| `local_cluster_e2e.py faults` | Passed; a hook before and one after the installation, and a Secret with data |
| `up` with databases, Kafka, Valkey and flags, then `test` | Passed in 178 s, on a copy with the open changes that add them |
| Website build without cache, with that cluster running | 138 s, 2.4 GiB of memory at the peak |

Not run: the workflows on GitHub before the pull request, macOS, and a computer with 8 GB.

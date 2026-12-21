# PRD: issue 389 (S1.8)

## Functional requirements

| ID | Requirement | Source |
| --- | --- | --- |
| FR-389-1 | Render cloud-init user data per node with the pinned k3s config (secrets encryption, NetworkPolicy controller kept enabled, etcd-s3 to R2 every 6 h, 14 days), `cluster-init` for role init or `server` for role join, WireGuard address binding. | S1.8 story, FR-7, owner |
| FR-389-2 | User data contains no secret: only presigned R2 GET and DELETE URLs (expiry <= 3600 s) of a per-node bootstrap object and its SHA-256; a scanner enforces it before any reinstall. | AC3 |
| FR-389-3 | First-boot script is idempotent: a second run changes nothing and ends with root Application Healthy. | AC1 |
| FR-389-4 | First boot stops with an error and applies nothing further when the installed sealing key fingerprint differs from the expected one. | AC2 |
| FR-389-5 | First boot deletes the bootstrap object after use. | AC3 |
| FR-389-6 | A reinstalled main server joins with `--server` and never `--cluster-init` once the cluster exists; the rehearsal node always starts a new one-node cluster. | AC4, AC7 |
| FR-389-7 | Pulumi keeps `ignoreChanges` on `userData` and `imageId`; a code change of them never replaces or reinstalls a server; upgrades go through the system-upgrade-controller (version pin file is the single source). | AC5 |
| FR-389-8 | A reinstall happens only when a reviewed config change bumps a node's `reinstall.generation`; the reinstall script mints a new URL and bootstrap object each time and the node joins with the current version. | AC6, owner |
| FR-389-9 | Guards: at most one main node per apply, generation +1 only, init only for a new main cluster, label `allow-destructive-infra-change` required, missing inputs or seam refuse, nodeCidrs must match. The PR summary marks pending reinstalls DESTRUCTIVE. | owner |
| FR-389-10 | The reinstall uses `PUT /v1/compute/instances/{id}` only; no API call can order, cancel or delete a server. | owner, S38.1 |
| FR-389-11 | Runbook: prerequisites and the rehearsal-first, one-main-node-at-a-time rollout with the comments the owner posts. | owner |
| FR-389-12 | `cluster.nodeCidrs` equals one `/32` per node public IPv4 before any reinstall (S4.4 amendment). | S4.4 |

## Non-functional requirements

| ID | Requirement |
| --- | --- |
| NFR-389-1 | 100% line and branch coverage of the new and changed Python modules; `make test-coverage` green. |
| NFR-389-2 | No secret value in the repository, logs, PR comments, artifacts or user data (NFR-12). |
| NFR-389-3 | First-boot script uses only the Python standard library. |
| NFR-389-4 | All downloads on the node are SHA-256 verified against reviewed pins. |
| NFR-389-5 | Every wait is bounded; failures exit non-zero with a one-line reason. |
| NFR-389-6 | Workflow keeps least privilege: secrets only on the credentialed steps, no `${{ }}` in `run:`, pinned actions. |
| NFR-389-7 | Structural, unit and CLI suites stay runnable without live credentials. |

## Open questions (answered with the recommended option)

- OQ-1 Pulumi-driven vs helper-driven reinstall: helper (architecture D1).
- OQ-2 flannel backend over WireGuard: vxlan on `wg0` (D9).
- OQ-3 sealing key namespace before S4.3: `kube-system` (controller default).

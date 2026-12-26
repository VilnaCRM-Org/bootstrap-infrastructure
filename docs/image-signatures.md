# Image signatures in the cluster

The add-on `platform/addons/policy-controller` checks who built an image before a pod of a
service starts (S6.4, issue 439). It is **off in test and prod**. Until it is on, the image
list of the [admission policies](admission-policies.md#images) is the only check in the
cluster, and the release workflows check the signatures before a digest gets into
`release.yaml`.

## What it checks

Only the namespaces with the label `vilna.io/tier=service` are checked; a namespace without it
is open to every image. An image must match
one of these policies:

| Policy | Images | Must have |
|---|---|---|
| `vilna-<service>` | `ghcr.io/vilnacrm-org/<service>` | The keyless build provenance of `service-publish.yml`, from a push to `main` of `VilnaCRM-Org/<service>` |
| `vilna-exemptions` | Exactly the digests in `exemptions` | Nothing. These are images of others: k6 for the synthetic load, and in test Schemathesis for the contract test of a service |

Any other image has no policy and gets the same treatment as a missing signature. The list
of services must equal the tenants, and the exemptions must equal `images.load`, in test also
`images.services`, of the add-on `admission-policies` (`tests/unit/test_signature_policy.py`).

## Why it reads the provenance

policy-controller v0.15.1 cannot read everything that cosign v3 writes. This was tested with
the published image of the website:

- It supports the new signature format only for attestations with a keyless signature. For a
  plain image signature it answers `bundle support for image signatures is not yet
  implemented`, and it refuses a key.
- It does not hand the certificate to a policy. A CUE rule on `githubWorkflowRepo` then finds
  no field and **accepts every repository**. The rule here is therefore Rego, reads the signed
  statement and refuses when a field is missing.

`service-publish.yml` makes the signature and the provenance in one job with one identity, so
the provenance proves the same origin.

The statement is worth only as much as the workflow that wrote it: a changed copy on a branch of
this repository could write any repository name. So the certificate must name `main` or one of
the commits in `workflowCommits`. The list equals `platform/signing/workflow-commits.txt`, and
Platform CI checks that each commit is on `main` and not older than the first signer.

**When a service moves its pin of `service-publish.yml`**, add the new commit to both files
first, in a pull request of its own. Remove an old commit once no service runs an image from it.
Otherwise `enforce` refuses the next image. The automatic releases
([automatic-releases.md](automatic-releases.md)) do not read this list: they accept every version
since `SIGNER_FLOOR`, so with `enforce` they can merge a release that the cluster then refuses.

What it does not check: the key of the owner. `scripts/_release_signatures.py` does, before
every release.

## Modes

| `mode` | Image without a trusted provenance | Controller does not answer |
|---|---|---|
| `warn` (default) | The pod starts, the client sees a warning | The pod starts after at most 10 seconds |
| `enforce` | The pod is refused | The pod is refused |

In `enforce` mode a check needs `ghcr.io` and, about once a day, the update server of Sigstore
(`tuf-repo-cdn.sigstore.dev`). Running pods are never touched, but a pod that moves to another
node is checked again. If one of the two is down, such a pod does not start. The controller also needs
the update server **to start itself**: without it v0.15.1 stops with `Failed to initialize TUF
client`. So a restart of the controller during such an outage blocks every new pod. That risk is why
`enforce` in prod is a decision of the owner.

## Rights

The chart is our own, from the manifests of v0.15.1, because the newest upstream chart
installs 0.13.1, reads every Secret of the cluster and has a clean-up hook with an image that
is not pinned. Ours reads Secrets only in its own namespace and cannot delete a webhook. A
service with a private image would need more: its pull Secret is not readable.

## Switch-on order

Each step is a pull request of its own, first in test and later in prod.

1. `policy-controller.enabled: true` in `platform/addons/namespaces/values-<env>.yaml`.
2. `enabled: true` in `platform/addons/policy-controller/values-<env>.yaml`, with `mode: warn`, and
   a share of the memory plan in `SHARES` of `scripts/platform_budget.py`, or the budget check fails.
   The policies need the definitions first, so Argo CD applies them in a second wave.
3. Release a service and run its synthetic load. The log of the controller must show no
   `failed policy` for a real image.
4. `mode: enforce`. To go back, set `mode: warn`.

To switch it off, set `enabled: false`. The definitions stay, because deleting them deletes
every policy. Nothing blocks pods when the webhooks are gone.

## Updating

Take the two definitions of the new tag from `config/300-clusterimagepolicy.yaml` and
`config/300-trustroot.yaml`, compare `config/` for new rights, and change the pin in
`platform/versions.yaml`. Then try the published image of a service against it with `mode:
enforce`, and try a wrong repository too: it must be refused.

## Not tested

- The add-on under Argo CD, with a running Rollout and in test or prod.
- The published container image: the tests ran the controller built from the same tag,
  because the network of the test machine could not serve it.
- A second replica and the change of the leader.
- An image that a branch or `workflow_dispatch` run really published: none exists. Instead
  the policy asked for another repository, branch, trigger, workflow and issuer, and refused
  the real image each time.

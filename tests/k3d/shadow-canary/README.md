# Shadow canary in a throwaway cluster

Two scripts that need a cluster. CI does not run them. The results are in the
[capability record](../../../specs/issue-307-k8s-native-platform/shadow-canary-capabilities.md).

| Script | Shows |
| --- | --- |
| `prove.py` | What Argo Rollouts, its Gateway API plugin and Traefik can do (S37.1) |
| `release.py` | A good, an aborted and a bad release of the real website chart, with the guard, a token rotation, the network policies and the admission policies in `Deny` (S37.7) |

Both refuse a cluster whose context has none of `lab`, `k3d` or `spike` in its name. They install and delete things in
it, so never use a cluster that anybody needs. All tokens in the scripts are made up.

## Prepare

1. Start k3s in a container, with the version of `platform/versions.yaml` and without its own Traefik, and make its
   context the current one.
2. Unpack the CRDs of the Traefik chart that `platform/addons/edge` pins. `<crds>` is the folder with the files
   `traefik.io_*.yaml`.
3. For `release.py`: a checkout of the website, `<website>`.

## Run

```bash
uv run --frozen python tests/k3d/shadow-canary/prove.py --context <context> --traefik-crds <crds>
```

Then, in a new cluster:

```bash
uv run --frozen python tests/k3d/shadow-canary/release.py --context <context> --traefik-crds <crds> --website <website>
```

`release.py` takes about four minutes, most of it for the kubelet to renew the mounted tokens. `--tags-only` (`prove.py`)
drops the digests of images, for a registry mirror that does not have them.

With `--self-heal` Argo CD delivers every version from a small Git server in the cluster, with the settings of our
Applications.

With `--github` the analysis keeps the metric of the plugin `github-verify`. Install the add-on `argo-rollouts` with
`verify.enabled` first, and give the plugin a stand-in for GitHub with `--api-url`
([component](../../../components/github-verify/README.md)).

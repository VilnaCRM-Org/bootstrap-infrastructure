# Looking into the clusters

Two ways, for two purposes:

| | Daily view | Emergency |
| --- | --- | --- |
| For | The owner in a browser, AI agents through MCP | One admin with `kubectl` |
| Rights | Read only, [the list](#what-the-view-may-read) | Everything (`cluster-admin`) |
| Login | GitHub team `infra-admins` at Cloudflare Access | The same, and then a personal certificate |
| State | The rights exist. The tool is not chosen yet ([design](../specs/issue-375-cluster-view/architecture.md)) | [Runbook](#emergency-access), not tried on a live cluster yet |

Every change still goes through git and Argo CD. Owner decision of 2026-12-24.

## What the view may read

The add-on `platform/addons/cluster-view` holds a ServiceAccount, one ClusterRole and a closed network in the namespace
`cluster-view`. It does not depend on the tool: whatever tool comes runs as this account, for people and for agents alike.
**Kubernetes enforces the list,** not the tool. The verbs are `get`, `list` and `watch`. Test has the rights now. Prod has
only the empty namespace, and gets the rights with the tool, after it works in test.

| For | Kinds, in all namespaces | API group |
| --- | --- | --- |
| Workloads | pods | core |
| | deployments, replicasets, statefulsets, daemonsets | `apps` |
| | jobs, cronjobs | `batch` |
| | horizontalpodautoscalers; poddisruptionbudgets | `autoscaling`; `policy` |
| Events | events | core, `events.k8s.io` |
| Network | services; endpointslices | core; `discovery.k8s.io` |
| | ingresses, networkpolicies | `networking.k8s.io` |
| | gatewayclasses, gateways, httproutes | `gateway.networking.k8s.io` |
| **Argo CD** | **applications**, applicationsets, appprojects | `argoproj.io` |
| **Releases** | **rollouts, analysisruns**, analysistemplates | `argoproj.io` |
| Nodes and limits | nodes, namespaces, resourcequotas, limitranges | core |
| | use of CPU and memory of nodes and pods (no `watch`) | `metrics.k8s.io` |
| Storage | persistentvolumes, persistentvolumeclaims; storageclasses | core; `storage.k8s.io` |
| **Platform add-ons** | certificates, certificaterequests, issuers | `cert-manager.io` |
| | prometheusrules, servicemonitors | `monitoring.coreos.com` |
| | vmagents, vmalerts, vmsingles | `operator.victoriametrics.com` |
| | validatingadmissionpolicies and their bindings | `admissionregistration.k8s.io` |
| | customresourcedefinitions: only schemas, a UI needs them to show the kinds above | `apiextensions.k8s.io` |

**Closed on purpose:**

| Closed | Why |
| --- | --- |
| Secrets, exec, attach, port-forward, proxy, impersonation, tokens, every write | They give a credential or a way to change something |
| **Pod logs** | A program can write a token, a header or a visitor's IP address into its log. The status page redacts even event lines, and nothing redacts a log on its way to an agent |
| **ConfigMaps** | Those of our charts are in git. The others are written by controllers at run time, and nobody reviews what they hold |
| vmalertmanagers | The object holds the raw configuration of the alert routes, the usual place of a webhook address |
| sealedsecrets, challenges, serviceaccounts, roles, helmcharts, leases | In git, or not needed for a diagnosis |

A tool shows an error or an empty page for a closed kind. That is right; do not add a right to make a page work.

What the rights cannot close: a pod spec shows the literal values of its environment variables, and events and conditions can
quote an error text. The specs come from this public repository. Everything that an agent reads goes to the provider of
its model. Kubernetes also gives every account its defaults: the list of API kinds, the version, and the question "may I".

`platform/rbac/cluster-view.yaml` pins the rights (PT015), and `tests/unit/test_cluster_view.py` refuses a wildcard, a
subresource, a write verb and the closed kinds.

**Take the rights away:** set `enabled: false` in `platform/addons/cluster-view/values-<env>.yaml` with the new digest. Argo CD
removes the account and its rights about 3 minutes after the merge, and every token of the account dies with it. Deleting them by
hand does not help, because Argo CD puts them back.

## Emergency access

For the time when Argo CD or the view is broken. **Not tried yet, so do test first.** Setting it up needs the rescue system once,
and that is also [break-glass drill](cloudflare-access.md#break-glass-drill-access-or-cloudflare-unavailable) 15 of the
[closing record](m-web-closing.md#drills).

Allow 30 minutes. The test cluster is away for about 10 to 15 of them, from step 4 to step 6. This is an estimate, nobody has
measured it. On Ubuntu, in an up-to-date checkout of `main`:

**1. Set your GitHub login and get the programs.** No output means that all checksums are right. It replaces `kubectl`
and `cloudflared` in `~/.local/bin`, if you have them there.

```bash
export ME=<your GitHub login>
uv run python scripts/platform_versions.py install-tools --pins platform/versions.yaml --dest ~/.local --only kubectl,cloudflared
```

**2. Make your key and request.** Prints the path of the request. The key stays in `~/.config/vilna-kube`.

```bash
uv run python scripts/contabo_kube_access.py request --environment test --login $ME
```

**3. Publish the rescue script.** Pushes one public file to the branch `rescue`, and prints three short lines and a hash.

```bash
uv run python scripts/contabo_kube_access.py rescue --environment test --login $ME --publish
```

**4. Sign it in the rescue system.** This restarts the server.

1. Contabo panel, server `rehearsal-1`, Rescue System: set a one-time root password and start it. Note the time.
2. Open the VNC console and log in as `root` with that password. Note the time again: the drill has its root shell.
3. Type the three lines of step 3. **Compare the whole hash** before you type the last one.
4. The script finds the disk, checks the node and your request, signs it and prints a **fingerprint of 16 characters**. Write it down.
5. Leave the rescue system in the panel. The server starts normally.

**5. Open the tunnel, in a second terminal.** The browser asks for the GitHub login at the first connection. Leave it running.

```bash
~/.local/bin/cloudflared access tcp --hostname kube-rehearsal-1.vilnacrmtest.com --url 127.0.0.1:16443
```

**6. Fetch the certificate.** Prints the path of your kubeconfig. While the server still starts it says `no answer`: repeat it after a minute.

```bash
uv run python scripts/contabo_kube_access.py collect --environment test --login $ME --fingerprint '<16 characters>'
```

**7. Check it.** `rehearsal-1` must be `Ready`.

```bash
~/.local/bin/kubectl --kubeconfig ~/.config/vilna-kube/test-$ME.yaml get nodes
```

**8. Clean up.** Then send Claude the date, the two times and the outcome for the drill record.

```bash
git push origin --delete rescue
```

**In an emergency** you need only steps 5 and 7. The certificate runs 30 days. Renew it before, with the tunnel open:

```bash
uv run python scripts/contabo_kube_access.py renew --environment test --login $ME
```

After it has run out, only another admin or the rescue system helps. The last day:
`openssl x509 -noout -enddate -in ~/.config/vilna-kube/test-$ME.crt`. If you do not want to renew every month, let it run out. Then an
emergency costs one restart of a node more. A second admin does not need the rescue system:
[Personal kube credentials](cloudflare-access.md#personal-kube-credentials).

### When something is wrong

| What you see | What to do |
| --- | --- |
| `wget: command not found` | `curl -Lo s <the same address>` |
| Another hash | Do not run it. GitHub keeps an old copy for up to 5 minutes, so wait and fetch it again. Still another one: leave the rescue system and tell Claude |
| No network in the rescue system | Leave it. Nothing was changed. The drill itself has passed if you had the root shell and could read the disk |
| `STOP: ...` | The reason is in the line, and nothing was signed. Leave the rescue system and tell Claude |
| `the cluster has another fingerprint` | Check the 16 characters. If they are right, stop and tell Claude: something sits between you and the cluster |
| `answered 404` | The tunnel leads to another node than the one of step 4, or the script did not end with `Now leave the rescue system` |
| `kubectl create failed` in `renew` | The tunnel is closed, or the certificate has run out |

### Prod, later

The same steps with `--environment prod`, on **one** node: `main-1`, `kube-main-1.vilnacrm.com` and local port 16444. For another node use
`--node main-2` in step 3 and its host name in step 5.

**Risk.** Prod has three nodes, and etcd needs two. While one is in the rescue system, the failure of a second one stops the API server
and every repair by Argo CD; pods that run keep running. Visitors should notice nothing, but that is what drill 16 has to prove,
and it has not been done. So: a quiet hour, a fresh etcd snapshot, and before the start all three tunnels `main-host-main-*`
`Healthy` in the Cloudflare dashboard. Run `make measure-site HOST=vilnacrm.com` meanwhile. Do not start a second node before
`kubectl get nodes` shows three times `Ready`.

### How the first admin is signed

Nobody can approve the first request, so the CA on the disk of the node has to sign it.

- **Why the VNC console.** The rescue system may offer SSH, but the Contabo firewall is outside the server: for `rehearsal-1` it
  accepts nothing, for the prod nodes only WireGuard. We do not open port 22 for this.
- **Into the rescue system** goes one file. `rescue` builds it from the reviewed `scripts/contabo_first_admin.sh` and your request,
  which is public. The hash is made on your computer and covers both, so nobody has to trust the branch or the network. That
  is stronger than a commit id, and shorter to type.
- **Out of it** goes nothing by hand. The script puts the certificate into a folder that k3s serves without a login (`/static/`, next to
  `/cacerts`). Only Cloudflare Access and the cluster itself reach that port, and a certificate is useless without its key.
- **The fingerprint** proves that the CA which `collect` gets is the one on the disk.
- The script signs only this request, only for the login that is written in it, and only on the node that is written in it. It writes two
  files: the certificate, and the binding of the admin group for k3s. The key of the CA never leaves the node and is never shown.

A new cluster has a new CA and no binding. Then move the old files in `~/.config/vilna-kube` away and repeat all steps.

### Take the emergency access away

Kubernetes cannot revoke a client certificate. Remove the person from the GitHub team `infra-admins` and revoke their Access session: that
closes the way in at once for new connections, not the certificate. For all admins together, delete `vilna-infra-admins.yaml` from
`/var/lib/rancher/k3s/server/manifests/` on its node, and then the ClusterRoleBinding of that name, in this order.

**Agents on the same computer run as you.** They could read your admin files or use your open tunnel. So close the tunnel after use, do
not let agents run `kubectl` or read `~/.config` without asking, and add this to `~/.claude/settings.json`. It closes the Read tool of
Claude Code, not a shell command that you allow:

```json
{"permissions": {"deny": ["Read(~/.config/vilna-kube/**)"]}}
```

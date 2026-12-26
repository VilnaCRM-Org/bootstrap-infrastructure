# A failed certificate

Issue [#716](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/716) (S36.34). There are four kinds of
certificates, and each fails in its own way. First find out which one it is.

| You see | Certificate | Go to |
| --- | --- | --- |
| A browser warns about `vilnacrm.com` or a host below it | The public one. Cloudflare makes and renews it | [Public](#public-certificate) |
| `CertificateNotReady` or `CertificateExpiresSoon` | One of cert-manager. It is off in test and prod today | [cert-manager](#cert-manager) |
| A Warning event `CertificateExpirationWarning`, or `x509: certificate has expired` between servers | Those of k3s itself, one year each | [k3s](#k3s) |
| Only your own `kubectl` says `Unauthorized` or that the certificate has expired | Your personal one, 30 days | [Personal kube credentials](../kube-access.md) |

Never switch the check off to get further, not with `curl -k` in a script and not with `insecure-skip-tls-verify`.

## Public certificate

Between the browser and Cloudflare. Nothing in the clusters takes part in it, so no pod and no rollback can repair it.

1. Look who issued it and when it ends. A name that does not fit means that the host is not covered: the free certificate
   covers `vilnacrm.com` and one level below it, not `a.b.vilnacrm.com`.

   ```bash
   openssl s_client -connect vilnacrm.com:443 -servername vilnacrm.com </dev/null | openssl x509 -noout -issuer -enddate -ext subjectAltName
   ```

2. `@Kravalg` opens SSL/TLS, Edge Certificates in the Cloudflare dashboard. The universal certificate must be `Active`.
3. It is not: look for a CAA record that does not allow the issuer, and at <https://www.cloudflarestatus.com>. The records of the
   zone are in the program under `pulumi/clusters`, so a wrong one is corrected by a reviewed pull request.
4. If nothing is wrong on our side, ask Cloudflare. Do not make the record "DNS only": that shows the address of the server, and
   the server has no public certificate and no open port 443.

## cert-manager

`kubectl` needs [personal kube credentials](../cloudflare-access.md#personal-kube-credentials). A certificate makes a request,
the request an order, the order a challenge. The last of them that exists names the reason:

```bash
kubectl get certificates,certificaterequests,orders,challenges -A
```

```bash
kubectl -n <namespace> describe challenge <name>
```

| Reason | Do |
| --- | --- |
| `403`, or the zone is not found | The Cloudflare token is wrong, has run out, or is for another zone. The owner makes a new one and seals it ([owner steps](../platform-tree.md)) |
| The record does not appear, or `NXDOMAIN` | Wait 10 minutes. Then look for an old `_acme-challenge` record in the zone |
| `rateLimited` | Let's Encrypt refuses more tries. Do not delete the Certificate to try again, that counts too. Wait until the time in the message, and test with `letsencrypt-staging` |
| `CAA` | A CAA record of the zone does not allow Let's Encrypt |
| No request exists at all | Look at the Application `cert-manager`. After a sync error, revert the commit |

The old certificate works until its last day, so there is time: `CertificateExpiresSoon` fires 14 days before. Do not delete the
Secret of the certificate. Traefik would lose the certificate that still works.

## k3s

k3s renews its own certificates only **when it starts**, and only those that end within 120 days. A server that ran for more than
245 days without a restart therefore shows the warning, and after 365 days the server is lost for the cluster. The
[k3s upgrades](k3s-upgrade.md) restart each server, so this normally never happens.

1. Read the dates on the server. `$IMAGE` is the one of [k3s upgrade](k3s-upgrade.md#2-upgrade-one-server):

   ```bash
   kubectl debug "node/<node>" --profile=sysadmin --quiet -i --image="$IMAGE" -- chroot /host k3s certificate check --output table
   ```

2. In prod one server after the other, and only while all three are `Ready`. Running pods go on during the restart:

   ```bash
   kubectl debug "node/<node>" --profile=sysadmin --quiet -i --image="$IMAGE" -- chroot /host systemd-run --on-active=5 systemctl restart k3s
   ```

3. The node is `Ready` again, and step 1 shows new dates. Only then the next server.
4. Delete the debug pods:

   ```bash
   kubectl get pods -o name | grep '^pod/node-debugger-' | xargs -r kubectl delete
   ```

**They have already run out,** and `kubectl` reaches nothing: a restart still renews them. Restart the server in the Contabo
panel. That is enough, because k3s starts with it.

The certificates of the CA of the cluster last ten years. A new CA ends every kubeconfig and every join token, so that is a
project of its own and not a step of this page.

## Afterwards

Write what failed and who noticed it into the issue. If no alert came, that is the more important finding.

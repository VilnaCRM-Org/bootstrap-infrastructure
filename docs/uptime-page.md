# Uptime page

`platform/addons/uptime-page` (issue 475) is the public page `https://uptime.vilnacrmtest.com`.
It shows whether the public hosts answer. [Gatus](https://github.com/TwiN/gatus) (Apache-2.0)
runs in the **test** cluster and asks prod through the internet, the way a visitor does. The
page needs no login, and everything on it is public.

It is not the [status page](status-page.md): that one shows the inside of the test cluster,
behind a login.

**Now:** the merge of this change starts the pod. The host does not exist before the steps in
[Enable](#enable).

## What it shows

| Group | Name | Address | A good answer |
| --- | --- | --- | --- |
| Live services | Website | `https://vilnacrm.com/` | 200, the marker of the website, under 5 seconds |
| | Website with www | `https://www.vilnacrm.com/` | The same |
| | App (opening soon) | `https://app.vilnacrm.com/` | 200, the text of the [holding page](holding-page.md), under 5 seconds |
| | Security certificate | `vilnacrm.com:443` | A valid certificate for more than 14 days |
| Test environment | Website, Website with www, Security certificate | `vilnacrmtest.com` | The same |
| | App | `https://app.vilnacrmtest.com/` | 200, the marker of the CRM app, under 5 seconds |

Each page is asked once a minute with one GET request, the certificate once an hour. The
certificate has its own line, because a late renewal is not an outage. An invalid
certificate also fails the pages.

**"App (opening soon)" is green when the holding page answers.** It does not say that an app
works. When the app replaces the holding page, the check fails until the entry is changed, so
change both together; a unit test compares them. In test the app has replaced it: `App` there
fails until the first release of the CRM runs ([CRM launch](crm-launch.md), steps 7 and 8).

`API`, `Accounts and sign-in` and the `App` of the live services are in `files/gatus.yaml` with `enabled: false`. They
are not asked and not on the page. To open one, set its real address and a marker, and remove
`enabled`. A new name or group starts a new history.

## Read a failed check

Point at a red bar, or click on a name. The lines name the reason:

| Lines with a cross | Meaning |
| --- | --- |
| `[STATUS] == 200` and `[STATUS] != any(403, 429)` | **The monitor was refused**, by Cloudflare or by the host. Visitors may be fine. See below |
| `[STATUS] == 200`, not the 403 line | The host gave another status, or none: no connection, an invalid certificate or a timeout after 10 seconds |
| Only `[BODY]` | Something answers, but not the right page |
| Only `[RESPONSE_TIME]` | It answers, but slower than 5 seconds |

The page never shows the text of an error, and neither does the log of the container `gatus`:
Gatus drops the text before it writes the log (`errors=0`). To find the reason, ask the host
yourself with `curl -v`. The JSON answer of the page also holds the status code.

### When Cloudflare refuses the monitor

The uptime check of the website, which runs on GitHub, got 403 from the prod zone. The likely
reason is Bot Fight Mode of Cloudflare, but nobody has proven it. Two facts: on 2026-12-24 one
request with the User-Agent of this monitor, from a workstation, got 200 from all six hosts;
and Cloudflare adds its bot script (`/cdn-cgi/challenge-platform/`) to the holding page of
prod, but not to that of test. The address of the test server is in a data centre, like those
of GitHub, so **a 403 is possible there, and only the first run can show it.**

The monitor says who it is: `VilnaCRM-Uptime/1.0 (+https://uptime.vilnacrmtest.com)`. It does
not pretend to be a browser. A refusal is shown as a failed check, never as healthy.

If it happens, do not switch off a protection of Cloudflare for it. Look in the Cloudflare
dashboard at Security, Events of `vilnacrm.com`, filter by the User-Agent and read which
service blocked it. What to do then is a decision of the owner.

## Limits

- **Test and prod are at the same provider.** An outage of all of Contabo takes both, and
  the page with them. So does an outage of Cloudflare: the monitor sees it, but nobody can
  open the page.
- **A gap is not uptime.** While the test server or the pod is away, nothing is measured. The
  percentages count only the checks that ran, so an outage of prod in a gap is missing. The
  bars do not show a gap either; only their times do.
- **The monitor checks its own internet first**, with one connection a minute to the public
  resolver 9.9.9.9. If that fails, it measures nothing, instead of calling everything down.
  The resolver is not from Cloudflare, so that an outage of Cloudflare still counts.
- **Look at the time of the last result.** If only TCP port 53 to 9.9.9.9 fails, Gatus skips every
  check although the hosts can be reached. The page then keeps showing the last results, which
  can be green and old.
- One place, once a minute: an outage below a minute can pass unseen, and a network problem of
  the test server alone can look like an outage.
- It reads one page of each host. A working start page does not prove that a form works.
- The pods have only IPv4, so problems of IPv6 stay unseen. Gatus uses IPv4 by itself.

The [external probe](cloudflare-access.md#external-probe) on GitHub asks this page too once its
host is published. It opens an issue when the page is away.

**Optional:** a free external monitor, such as UptimeRobot or Better Stack (issue 705), would
close the first gap. It needs an account, so it is a decision of the owner. Nothing here
depends on it.

## History

Gatus writes a SQLite file to a volume of 128 MiB. The volume uses the default storage class
of k3s (`local-path`), like the metrics store. The history survives a restart of the pod and an
upgrade.

| Data | Kept |
| --- | --- |
| Single checks | The last 100 of each name: about 1 hour 40 minutes for a page, four days for a certificate |
| Changes between good and bad | The last 50 of each name |
| Uptime and response time | 30 days |

`local-path` does not enforce the size. The numbers above are the limit: with 7 names that
were full, the files took 4.4 MiB, of which 4 MiB is the write-ahead log, which SQLite uses again.

**A reinstall of the test server deletes the history**, because the volume is on its disk.
There is no backup: the history helps to look back, it is no record. Turning the page off keeps
the volume (`keep`, and `Prune=false,Delete=false`).

## Messages

Nobody gets a message now. The receiver is a decision of the owner, and its address is a
secret. All that is missing:

1. Create the Secret `uptime-page-alerts` in the namespace `uptime-page`. Its key
   `alerting.yaml` holds the provider in the form of the
   [Gatus documentation](https://github.com/TwiN/gatus#alerting):

   ```yaml
   alerting:
     slack:
       webhook-url: <the address>
   ```

   Never commit it. Sealed Secrets does not work in this namespace yet
   ([Sealed Secrets](platform-tree.md#sealed-secrets), `additionalNamespaces`).
2. Set `alerts.type` in `values-test.yaml` to the name of the provider, here `slack`. The pod
   does not start without the Secret, so the Secret comes first.

Then the live services send a message after three failed checks in a row, and one when two are
good again. For the certificate, which is checked once an hour, that takes two to three hours.
The test environment sends none. A provider must be reachable by HTTPS on port 443; mail on
port 587 also needs a rule in the NetworkPolicy. After a change of the Secret, restart the pod.

vmagent does not read Gatus. Gatus serves its metrics on the port of the page, and a scrape
needs a Role, a ServiceMonitor and a network rule. The messages above do not need it.

## How it works

One pod has two containers:

1. `gatus` asks the hosts and keeps the history. Its port 8081 is closed to everybody but the
   kubelet and the proxy.
2. `proxy` (nginx, port 8080) is what the tunnel reaches. Gatus cannot send headers of its
   own, so the proxy adds `X-Robots-Tag: noindex, nofollow` and the security headers. It lets
   only GET and HEAD through and replaces the text of server errors. Port 8082 answers only the
   readiness probe of the kubelet. A browser and Cloudflare may keep only good answers for files,
   for five minutes; pages, results and every error are `no-store`.
   `make test-platform-tenancy` tests this in the real image.

The tunnel leads straight to the proxy, past Traefik, so the page also answers while the edge
of test is broken.

**What protects it.**

- Nobody can change anything: there is no login and no form, the settings are in git, and no
  check accepts results from outside.
- Host names, addresses and error texts are hidden, and a failed condition does not show what
  it got.
- The NetworkPolicy admits only the ingress connector on 8080. The pod reaches only the DNS of
  the cluster, public addresses on port 443, and 9.9.9.9 on port 53. It cannot ask anything
  inside the cluster or any node of test and prod, not even by a wrong entry.
- A flood cannot stop the checks. The proxy lets 20 requests a second and 40 at a time through,
  for all visitors together, and answers the rest with 429. A first visit needs about ten. During
  a flood a real visitor can get the 429 too; the measuring goes on. One shared limit is a choice:
  Cloudflare sends the address of the visitor (`CF-Connecting-IP`), so a limit per visitor would be
  possible, but many addresses together could pass it. The price is that one visitor can use up
  the limit for a while.
- The pod has no ServiceAccount token, no right in the cluster, no root user and a read-only
  root file system. It runs with the Pod Security profile `restricted`.
- Access logs are off, so no address of a visitor is stored.

Prod never has the page. PT017 refuses its three switches there, and the Pulumi program and the
pre-apply guard refuse the host `uptime` for the stack `main`.

## Cost and speed

Measured on 2026-12-24 with the pinned images, the rendered configuration and the limits of the
chart, on a workstation:

| What | Value |
| --- | --- |
| From the start of both containers to the first answer | 0.6 seconds |
| First results of all eight checks | 2 seconds |
| Memory of `gatus` | 19 to 38 MiB; peak 74 MiB with 7 checks a second and 400 page requests |
| Memory of `proxy` | 3 to 8 MiB; peak 9 MiB |
| 20,000 requests in 3 seconds, 100 at a time | 104 answered, the rest 429; `gatus` used 0.06 seconds of CPU, and its probe always answered |
| Size of the page for a new visitor | 190 KiB compressed |
| Time of the first page and its data at the pod | 4 ms and 1 ms |

Requested are 40 MiB and 15m CPU, with limits of 128 and 32 MiB.

## Enable

Needs: the ingress connector of test, which runs.

1. **Merge the pull request of this add-on** (owner). Argo CD creates the namespace, the volume
   and the pod. Nothing is public. No `/pulumi` command belongs to this step. Two Applications
   sync at the same time, so the first sync of `uptime-page` can fail because the namespace is
   not there yet. Argo CD then tries again five times, for about 155 seconds in all.
2. Look at [status.vilnacrmtest.com](https://status.vilnacrmtest.com): the Applications
   `uptime-page`, `namespaces` and `cloudflared` are Synced and Healthy. `Healthy` includes that
   Gatus answers through the proxy. **Do not go on before that.** If `uptime-page` still fails
   after about three minutes, Argo CD does not try this commit again. The next commit on `main`
   starts it, or a manual sync: see
   [If the first sync fails](platform-tree.md#if-the-first-sync-fails), with
   `application uptime-page`.
3. Add `uptime` to the **next pull request that runs `/pulumi test up` anyway**. It needs no pull
   request of its own, but it cannot be in the one of step 1 (see below). The change is `uptime`
   in `publicHosts.hosts` of `pulumi/clusters/Pulumi.rehearsal.yaml`, and three tests that pin
   the list:
   `test_the_host_is_not_published_before_the_pod_runs`,
   `test_committed_public_hosts_follow_enable_order_and_survive_rewrite` and
   `test_hosts_of_the_test_stack`.
4. Run `/pulumi test preview` on it. For this page it must show exactly one create
   (`zt-dns-public-uptime`) and one update (`zt-config-rehearsal-ingress`).
5. Run `/pulumi test up` while the pull request is open; the **owner approves** the run in the
   environment `contabo-test`. For some seconds the host can answer 404, until the connector has
   the new rule.
6. Check the page as below, then **merge** on the same day (owner). A nightly drift check between
   the apply and the merge fails, because `main` does not know the protected record yet.

There is no step for prod.

**Why the host is not in the first pull request.** Argo CD deploys only what is on `main`, and
`/pulumi test up` runs only while its pull request is open (`Refuse a stale PR head` in
`contabo-pulumi.yml`).

- Apply first, then merge: the host is public while no pod runs, and answers 502.
- Merge first: the pull request is closed, so its apply is refused. Until another pull request
  applies the change, the site probe asks `uptime.vilnacrmtest.com` every half hour, because it
  reads `main`, and opens an issue. The nightly drift check is red as well (`pending`).

### Check after the first deployment

1. `curl -sI https://uptime.vilnacrmtest.com/` gives 200 and
   `x-robots-tag: noindex, nofollow`.
2. `curl -s -o /dev/null -w '%{http_code}\n' -X POST https://uptime.vilnacrmtest.com/` gives
   405.
3. **Does Cloudflare let the monitor in?** This lists the last status of each check. It must be
   200; a 403 means [the monitor was refused](#when-cloudflare-refuses-the-monitor). A
   certificate has no status (`null`):

   ```bash
   curl -s https://uptime.vilnacrmtest.com/api/v1/endpoints/statuses |
     jq -r '.[] | "\(.group), \(.name): \(.results[-1].status) \(.results[-1].success)"'
   ```

4. Run it again after a day. Bot rules can start later than the first request.

| Answer | Meaning |
| --- | --- |
| 503 with a text | The proxy runs, Gatus does not |
| 502 | The connector does not reach the pod |
| 404 without a text | The tunnel has no rule for the host |

## Turn it off

1. Take the host away first, as in "Removing a record" in
   [Cloudflare Access](cloudflare-access.md#public-hosts-s310), with the URN
   `zt-dns-public-uptime`.
2. Set `enabled: false` in `platform/addons/uptime-page/values-test.yaml` and leave `keep: true`.
   After the merge Argo CD removes the Deployment, the Service, the ConfigMap and the policy
   `uptime-page` by itself. The closed network (`default-deny`) and the history stay. They are
   also the reason why it works: Argo CD never prunes the last object of an add-on.
3. Check it. Only the policy `default-deny`, the volume claim and `kube-root-ca.crt` may be left:

   ```bash
   kubectl --context <cluster-context> -n uptime-page \
     get deployment,pod,service,configmap,networkpolicy,pvc
   ```

   Do not delete the pod or the Deployment by hand: while the switch is on, both come back. If
   objects are left after the merge, start the manual sync with prune of the
   [holding page](holding-page.md#remove-the-add-on), with `application uptime-page`.

**In an emergency** start with step 2; from then on the host answers 502. The pull request
changes these files, and nothing else:

| File | Change |
| --- | --- |
| `platform/addons/uptime-page/values-test.yaml` | `enabled: false` |
| `platform/versions.yaml` | `addons.uptime-page.chart.digest`, from `uv run python scripts/platform_versions.py digest --chart platform/addons/uptime-page` |
| `platform/addons/uptime-page/tests/uptime_page_test.yaml` | The counts in "is on with the committed values of test" |
| `tests/unit/test_platform_status_page.py` | `test_the_whole_page_is_on_only_in_test`, which covers both pages |

To cut only the way from the connector, set `uptimePage.enabled: false` in
`platform/addons/cloudflared/values-test.yaml` instead. That needs the digest of `cloudflared` in
`platform/versions.yaml`, the egress rule and the count in "test adds only the status page and the
uptime page as origins" (`cloudflared_test.yaml`), and the same unit test.

**To remove everything, with the history:** after step 2 set `keep: false` and turn off
`uptime-page` in the add-on `namespaces`, in one pull request. Argo CD deletes neither the
namespace nor the volume claim (`Prune=false`), and it leaves the last objects alone. So delete the
namespace by hand after the merge. This deletes the history for good:

```bash
kubectl --context <cluster-context> delete namespace uptime-page
```

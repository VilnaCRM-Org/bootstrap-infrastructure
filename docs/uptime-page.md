# Uptime page

`platform/addons/uptime-page` (issue 475) is the public page `https://uptime.vilnacrm.com`.
It shows whether the public hosts answer. [Gatus](https://github.com/TwiN/gatus) (Apache-2.0)
runs in the **test** cluster and asks prod through the internet, the way a visitor does. The
page needs no login, and everything on it is public.

It is not the [status page](status-page.md): that one shows the inside of the test cluster,
behind a login.

**The address is in the zone of prod, the page is in the test cluster.** Prod has one DNS record
for it and nothing else: no pod, no route and no rule. [The address](#the-address) has the reasons
and the risks.

The pod runs in test since the merge of its add-on. The steps in [Enable](#enable) make the host.

## What it shows

| Group | Name | Address | A good answer |
| --- | --- | --- | --- |
| Live services | Website | `https://vilnacrm.com/` | 200, the marker of the website, under 5 seconds |
| | Website with www | `https://www.vilnacrm.com/` | The same |
| | App | `https://app.vilnacrm.com/` | 200, the marker of the CRM app, under 5 seconds |
| | Security certificate | `vilnacrm.com:443` | A valid certificate for more than 14 days |
| Test environment | Website, Website with www, Security certificate | `vilnacrmtest.com` | The same |
| | App | `https://app.vilnacrmtest.com/` | 200, the marker of the CRM app, under 5 seconds |

Each page is asked once a minute with one GET request, the certificate once an hour. The
certificate has its own line, because a late renewal is not an outage. An invalid
certificate also fails the pages.

**`App` looks for the CRM.** Until its launch the check was called "App (opening soon)" and looked for the
holding page. When the [holding page comes back](crm-launch.md#holding-page-back), the check fails until the
entry is changed, so change both together; a unit test compares them.

`API` and `Accounts and sign-in` are in `files/gatus.yaml` with `enabled: false`. They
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

The monitor says who it is: `VilnaCRM-Uptime/1.0 (+https://uptime.vilnacrm.com)`. It does
not pretend to be a browser. A refusal is shown as a failed check, never as healthy.

On 2026-12-27 the owner decided to turn Bot Fight Mode off for prod
([steps](edge-and-logs.md#bot-fight-mode-of-prod)). Once that is done, a 403 has another reason.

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
- No cookie passes the proxy, in either direction (see [The address](#the-address)).

The prod cluster never has the page: PT017 refuses its three switches there.

## The address

`zeroTrust.uptimePage` is in both stack files, because each Cloudflare token may write only the
zone of its own stack:

| Stack | Declares | Does not have |
| --- | --- | --- |
| `rehearsal` (test) | The rule `uptime.vilnacrm.com` in its ingress tunnel, to the Service of the page | A record in the zone `vilnacrmtest.com` |
| `main` (prod) | The proxied CNAME `zt-dns-uptime-page` in the zone `vilnacrm.com`, to the tunnel of test | A rule in the prod tunnel |

| Key | Meaning |
| --- | --- |
| `enabled` | Only the boolean `true` counts |
| `tunnelId` | The id of the tunnel `rehearsal-ingress`. It is not secret. Both files must name the same one |

The prod stack cannot read a value of the test stack, so the id is committed. It is `tunnelIds.ingress`
in the outputs at the end of the log of a `/pulumi test up`. The guard compares both files in every run,
and in every preview of test it compares the id with the real tunnel, also while the route is off.
**Prod cannot make this second check, and nothing enforces the order.** So always run the preview of test
at the same commit before prod.

If the tunnel of test must be made again, use one pull request, and merge it only at the end. First write a
value that starts with `REPLACE_WITH_` in both files, which declares nothing, and run only
`/pulumi test up`. Then commit the new id in both files and follow [Enable](#enable) with two differences: **leave the record
`uptime` in the dashboard**, because Pulumi manages it, and prod shows one update of it instead of a create. Between the two commits the unit tests are red, because they require
a real id.

The host, the origin and the two stacks are fixed in the program and in the guard. The guard refuses
every other record that names the tunnel of another stack, and every rule of a tunnel that the
file of its stack does not declare. `publicHosts.hosts` does not know `uptime`, so `uptime.vilnacrmtest.com` cannot be opened by
mistake.

### What the zone of prod does to the page

| Rule of the zone, from `pulumi/clusters` | Effect on this host |
| --- | --- |
| Always HTTPS, TLS 1.2 or newer | Applies, and is wanted. The certificate of Cloudflare covers names of the first level |
| Browser cache "respect the origin headers" | Keeps the `no-store` and the five minutes of the proxy |
| Free managed WAF, on all requests | Applies. The page takes only GET and HEAD and has no form |
| No-store for errors (`edge-cache-static-no-store`) | Does not match: it names only the apex, `www` and `app` |
| Holding page and website | Do not match: they are routes of the prod cluster, which never sees this host |

So `noindex` and the other headers of the proxy arrive unchanged. The code does not show what
somebody set in the dashboard by hand (Cache Rules, Redirect Rules, Page Rules, Workers Routes), so
the owner looks there once, in the steps below. Bot Fight Mode counts for the whole zone. While
it is on, it can add its script to the page, and it can refuse the site probe on GitHub with a 403.

### The risk of the parent domain

A page of the test cluster now stands under `vilnacrm.com`. Who takes over the test cluster can show
anything at `https://uptime.vilnacrm.com`, with a valid certificate and a name that people trust. That
page can also:

- read each cookie that a site sets for the whole domain (`Domain=vilnacrm.com`), when a visitor
  opens it;
- set cookies for the whole domain, which `vilnacrm.com` and `app.vilnacrm.com` then receive;
- send requests to `app.vilnacrm.com` that count as same-site, so `SameSite` does not stop them.

What limits it:

- The tunnel of test gets only this one name of the prod zone. The website, the app and the servers of
  prod do not depend on it, and it gives no access to them.
- While the test cluster is healthy, the proxy drops every cookie in both directions, and the policy
  of the page admits no script of another host and no frame. This does not help against somebody who
  owns the cluster.
- The owner can take the name away from the test cluster by deleting its record. **Only that helps
  after a break-in**, see [After a break-in](#after-a-break-in-into-the-test-cluster).

**A rule for the sites of prod follows from it.** The login of the CRM must use cookies for its own host
only, best with the prefix `__Host-`, a CSRF check that does not rely on `SameSite`, and no
`*.vilnacrm.com` in a list of allowed origins. Nothing in this repository can check that.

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

The add-on is merged and Argo CD runs the pod. The address comes in one pull request for both stacks,
because the record and the route belong together.

1. Look at [status.vilnacrmtest.com](https://status.vilnacrmtest.com): the Applications
   `uptime-page`, `namespaces` and `cloudflared` are Synced and Healthy. `Healthy` includes that
   Gatus answers through the proxy. **Do not go on before that.** If `uptime-page` fails, see
   [If the first sync fails](platform-tree.md#if-the-first-sync-fails), with
   `application uptime-page`.
2. In the dashboard of the zone `vilnacrm.com` (owner): there is no record with the name `uptime`
   (delete one that Pulumi does not manage by hand first, else the create fails), and no Cache Rule, Redirect Rule, Page Rule or Workers Route covers `*.vilnacrm.com`.
3. `/pulumi test preview`. For this page it shows exactly one update, `zt-config-rehearsal-ingress`.
   The guard fails here when the id is wrong. The first pull request also switches on the login of the
   [cluster view](cloudflare-access.md#cluster-view), so there the whole preview is this update and two
   creates, `zt-app-cluster-view` and `zt-dns-cluster-view`. No replace, no delete.
4. `/pulumi test up`; the **owner approves** the run in the environment `contabo-test`. Nothing is
   public yet: the route waits for a name.
5. `/pulumi prod preview`. It shows exactly one create, `zt-dns-uptime-page`, and no update, delete or
   replace.
6. `/pulumi prod up`; the **owner approves** it in `contabo-prod`. **From here the page is public.**
7. Check the page as below, then **merge** on the same day (owner). Between the apply and the merge
   the nightly drift check fails, because `main` does not know the record and the route yet. Do steps 4 to
   7 without a night (01:43 UTC) in between: an open drift issue of test also blocks `/pulumi prod up`.
8. Until the merge, the pod still has the proxy of `main`, which lets cookies through. Gatus has no login
   and does not use them. After the merge, wait until `uptime-page` is Synced and check the page again.

**The order matters.** Prod first would send visitors to a tunnel without a route, which answers 404.
A merge first closes the pull request, and `/pulumi` refuses a closed one (`Refuse a stale PR head` in
`contabo-pulumi.yml`). Until another pull request applies the change, the site probe would ask the host
every half hour, because it reads `main`, and open an issue.

### Check after the first deployment

1. `curl -sI https://uptime.vilnacrm.com/` gives 200 and
   `x-robots-tag: noindex, nofollow`.
2. `curl -s -o /dev/null -w '%{http_code}\n' -X POST https://uptime.vilnacrm.com/` gives
   405.
   Then `dig +short uptime.vilnacrmtest.com` gives nothing.
3. **Does Cloudflare let the monitor in?** This lists the last status of each check. It must be
   200; a 403 means [the monitor was refused](#when-cloudflare-refuses-the-monitor). A
   certificate has no status (`null`):

   ```bash
   curl -s https://uptime.vilnacrm.com/api/v1/endpoints/statuses |
     jq -r '.[] | "\(.group), \(.name): \(.results[-1].status) \(.results[-1].success)"'
   ```

4. Run it again after a day. Bot rules can start later than the first request.

| Answer | Meaning |
| --- | --- |
| 503 with a text | The proxy runs, Gatus does not |
| 502 | The connector does not reach the pod |
| 404 without a text | The tunnel has no rule for the host |
| 530 with the error 1033 or 1016 | The tunnel of the record is not there or has no connector. Compare `tunnelId` |

## Turn it off

1. **Close the address:** set `uptimePage.enabled: false` in `pulumi/clusters/Pulumi.rehearsal.yaml`,
   and nothing in the file of prod. `/pulumi test preview` shows one update
   (`zt-config-rehearsal-ingress`), then `/pulumi test up` and the merge. The host answers 404, and
   the site probe stops asking it. One test pins the open host:
   take its line out of `test_hosts_of_the_test_stack` (`tests/unit/test_contabo_site_probe.py`). The
   record stays, because it is protected. **This is enough only while the test cluster is trusted.**
   With `enabled: false` in the file of prod too, also change
   `test_committed_uptime_page_names_one_tunnel_in_both_stacks`
   (`tests/unit/test_contabo_preapply_guard.py`).

   To take the record away as well, use "Removing a record" in
   [Cloudflare Access](cloudflare-access.md#public-hosts-s310) on the stack `main`, with the URN
   `zt-dns-uptime-page`, and set `enabled: false` in both files.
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
`platform/versions.yaml`, the egress rule and the counts in "test adds only the status page, the uptime
page and the cluster view as origins" and "one switch closes the way to the cluster view"
(`cloudflared_test.yaml`), and the same unit test.

### After a break-in into the test cluster

The switches above do not help then. The connector in the cluster applies the rules of the tunnel, and
whoever has its token can run a connector of their own that ignores them. The record keeps sending the
visitors of `uptime.vilnacrm.com` there. So take the name away first (owner):

1. **At once:** delete the record `uptime` in the Cloudflare dashboard, zone `vilnacrm.com`, DNS. Prod
   needs nothing else, and the website and the app do not notice it.
2. Do not run `/pulumi prod up` before step 3 is done: it can make the record again.
3. Take the record out of the state of the stack `main` and set `enabled: false` in both files, as in
   step 1 of [Turn it off](#turn-it-off).
4. Refresh the token of the tunnel, **then disconnect all its connectors**, then rebuild the test cluster
   ("Rotation" in [Cloudflare Access](cloudflare-access.md#tokens)). The refresh alone leaves a foreign
   connector running.
5. To bring the address back, set `uptimePage.enabled: true` in both files again, with the two tests of
   [Turn it off](#turn-it-off), and follow [Enable](#enable). Do it only when the dashboard lists no
   connector of the tunnel except ours. The tunnel id stays the same, so the guard cannot see this.

### Remove everything

**To remove everything, with the history:** after step 2 set `keep: false` and turn off
`uptime-page` in the add-on `namespaces`, in one pull request. Argo CD deletes neither the
namespace nor the volume claim (`Prune=false`), and it leaves the last objects alone. So delete the
namespace by hand after the merge. This deletes the history for good:

```bash
kubectl --context <cluster-context> annotate namespace uptime-page vilna.io/delete-approved=true
```

```bash
kubectl --context <cluster-context> delete namespace uptime-page
```

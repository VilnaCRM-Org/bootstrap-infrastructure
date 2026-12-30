# Loss of the prod site

Issues [#645](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/645) (S29.8) and
[#757](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/757) (S38.9). All three prod servers are in one Contabo
region. If the region is gone, the test server in the United Kingdom answers for prod while prod is built again.

**`@Kravalg` decides** that the site is lost. Do not switch for an outage that Contabo ends within the hour: the switch and
the way back are two prod applies.

## What the stopgap is, and what it is not

- It serves the website of test under `vilnacrm.com`, `www` and `app`. That is a newer build with the settings of test.
- One server and no reserve. Test stays reachable under its own names.
- The records stay in the zone `vilnacrm.com`, so its certificate, its TLS settings and its firewall rules stay too.
- No data of prod is on it. Today the site has none. When the
  [databases](../databases.md) hold prod data, step 3 comes before step 2.

## The two switches

Both are keys of `contabo-clusters:zeroTrust.publicHosts`, unset in normal times
([public hosts](../cloudflare-access.md#public-hosts-s310)).

| Key | File | Effect |
| --- | --- | --- |
| `standInFor: vilnacrm.com` | `pulumi/clusters/Pulumi.rehearsal.yaml` | The ingress tunnel of test also answers `vilnacrm.com`, `www` and `app`, and sends them to the edge under the names of test. It has no rule for `api`. No DNS record changes, and no visitor sees a difference |
| `standInTunnel: <tunnel id>` | `pulumi/clusters/Pulumi.main.yaml` | The four public records of prod point to that tunnel. Four updates in place, nothing else. The preview warns `points to the stand-in tunnel` |

**The API stays away.** `api.vilnacrm.com` moves with the others, but the test cluster does not serve this name: it answers 404
until prod is back.

**The first one always comes first.** A record that points to a tunnel without a rule for its name gives 404.

The first switch can be applied on a quiet day. Then the incident needs one apply instead of two. `@Kravalg` decides this.

## Steps

1. **Save the records.** In the Cloudflare dashboard: `vilnacrm.com`, DNS, Records, Import and Export, Export. Keep the file
   as `before.txt`. It has no secret, but do not commit it.
2. **Switch.**
   1. Pull request with `standInFor: vilnacrm.com` in `Pulumi.rehearsal.yaml`, if it is not there yet. `/pulumi test preview`
      must show one update of the tunnel configuration. Then `/pulumi test up` and the approval.
   2. Read the id of the ingress tunnel of test: the output `tunnelIds` of that apply, or the dashboard under Zero Trust,
      Networks, Tunnels. The id is not secret.
   3. Pull request with `standInTunnel: <tunnel id>` in `Pulumi.main.yaml`. `/pulumi prod preview` must show **four updates of
      DNS records and nothing else**. Then `/pulumi prod up` and the approval.
   4. Export the records again as `after.txt` and compare. No other record may differ:

      ```bash
      uv run python scripts/site_loss_records.py before.txt after.txt --switched vilnacrm.com www.vilnacrm.com app.vilnacrm.com api.vilnacrm.com
      ```

   5. Look from outside:

      ```bash
      make edge-tls-probe HOST=vilnacrm.com WAF=1
      ```

      ```bash
      uv run python scripts/contabo_site_probe.py pulumi/clusters/Pulumi.main.yaml pulumi/clusters/Pulumi.rehearsal.yaml
      ```

      `vilnacrm.com`, `www` and `app` answer. The probe reports `api.vilnacrm.com`, which answers 404 until prod is back, and
      the `kube-main` hosts, because those servers are gone.
3. **Data**, only when prod has databases: restore the newest state of `backups-pg` on the test cluster
   ([PostgreSQL restore](postgres-restore.md)). Write down two times: from the start of the restore until the checks pass, and
   how old the newest restored row is. The second must be 5 minutes or less.
4. **Build prod again.** First choice from git: [Rebuilding the main cluster](../k3s-node-bootstrap.md#rebuilding-the-main-cluster)
   with the next number in `clusterRebuild`. This works on the servers that Contabo brings back under the **same ids**. New
   servers with other ids cannot be adopted in their place today: [Replace the server](node-loss.md#replace-the-server), step 5.
   With state that is only in etcd, [restore etcd](etcd-restore-contabo.md) on
   the first new server instead.
5. **Way back.** When prod answers inside (every Application `Synced` and `Healthy`): a pull request that removes `standInTunnel`.
   The preview shows the same four updates backwards. After the apply export the records once more; now nothing may differ
   from `before.txt`:

   ```bash
   uv run python scripts/site_loss_records.py before.txt back.txt
   ```

   Then remove `standInFor`, unless it stays on purpose.

## When the apply does not work

The prod apply also reads the Contabo API. It fails if Contabo does not answer, and also if Contabo answers but no longer lists the
lost servers (check P5 in [Contabo provider](../contabo-provider.md)). In both cases `@Kravalg` changes them by hand in the dashboard: edit the four `CNAME` records (`vilnacrm.com`, `www`, `app`, `api`) and set the target to
`<tunnel id>.cfargotunnel.com`, still proxied. Nothing else. Afterwards commit `standInTunnel` with the same id **and
apply it** as soon as an apply works. The preview shows the four updates, which set what is already there. Without this apply
Pulumi does not know of the change by hand, and step 5 moves nothing back although its preview looks clean.

If GitHub is down too, `standInFor` cannot be applied. That is the reason to apply it before.

## Times

| Time | Value | From |
| --- | --- | --- |
| Rebuild of a cluster from git | Not measured yet | S1.13, [#394](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/394) |
| Switch: decision until `vilnacrm.com` answers from test | Not measured yet | The rehearsal below |
| Site-loss RTO and RPO with data | Not measured yet | S38.9, when the databases are on |

For orientation: one `/pulumi test up` without a reinstall took 6 min 36 s on 2026-12-23
([time to first serve](../time-to-first-serve.md)).

## Rehearsal

The switch can be rehearsed on prod only with a real, short change of what visitors see: do it at a quiet hour with the
steps 1, 2 and 5. Everything until step 2.1 is invisible. Write the times into the table above and the date into the
[inventory](README.md), and correct the step that was wrong.

## What is proven

Unit tests: the two keys change exactly the rules and the public records, on the right stack, and the preview guard
expects the same. `cloudflared` 2026.12.0 accepts the rules and picks the right one for each name. **Only a live rehearsal can
prove:** that a redirect of the website does not send a visitor to `vilnacrmtest.com`, that Cloudflare routes the names of the prod zone to the test tunnel, that the edge of test answers under the
rewritten name, the apply with a dead Contabo region, and every time in the table.

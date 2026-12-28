# Age and upgrades of Kubernetes

The clusters must run a Kubernetes minor version within 90 days after a newer one came out (FR-9).
`scripts/k3s_upgrades.py` checks this, and that upgrades go in the right order (S4.5, issue 423).

**The rule is broken today.** `pulumi/clusters/k3s-pin.json` pins 1.34. Its support ended on
2026-10-27, and 1.37 has been out since 2026-08-26. The way to 1.37 is three upgrades: 1.35, 1.36, 1.37.
The check therefore only warns in CI (`make test-platform-upkeep`, a step of `Platform checks`).
When the owner has decided the date, take `--warn` out of that target. How to upgrade the servers is in
[k3s upgrade](runbooks/k3s-upgrade.md).

## The record

`platform/k3s-upgrades.yaml` holds the release dates of the minors and one entry per upgrade.

```bash
python scripts/k3s_upgrades.py check
```

| Rule | Fails when |
| --- | --- |
| KU001 | A file has another shape |
| KU002 | A minor newer than the pin has been out for more than 90 days |
| KU003 | Nobody has compared the list with <https://kubernetes.io/releases/> for 90 days, or it lacks the pinned minor |
| KU004 | An upgrade of test or of prod skips a minor, goes back, starts before prod is done with the version before, or has a day in the future, or the pinned version has no entry |
| KU005 | Prod started less than 14 days after test, or without the name of the etcd snapshot, or `prod.done` is before `prod.start` |

With `--warn` only KU002 and KU003 are warnings; the others fail.

## One upgrade

1. Take the next minor, never two at once. Read its removed APIs and run the checks of the charts against it.
2. Change the pin and add the entry with its `version`. Upgrade test, then write `test.done`.
3. Wait 14 days.
4. Take an etcd snapshot of prod. Write `prod.start` and `prod.snapshot` into the record.
5. Ask before the first server of prod is touched. It exits with 1 when something is missing:

   ```bash
   python scripts/k3s_upgrades.py may-start --version v1.35.8+k3s1
   ```

6. Upgrade prod one server after the other.
7. When every server of prod is `Ready` with the new version, write `prod.done` in a pull request at once. An upgrade writes
   no boot report, so without this day the plan refuses to join a reinstalled server (RI016). A lost server may be missing only when its node is
   deleted and it comes back only by a reinstall ([why](runbooks/k3s-upgrade.md#a-server-is-lost-in-the-middle-of-the-upgrade)). After a way back to the
   old version, take the whole `prod` of this version out **before the pin is raised again**.

The script reads and changes no cluster. The commands for a server are in
[Upgrade k3s](runbooks/k3s-upgrade.md).

## Why no upgrade controller

S4.5 names Plans of the system-upgrade-controller. Instead there are the runbook and this
record; the owner accepted that on 2026-12-26. The controller needs a privileged pod with access to the root of each host, for four servers and
a few upgrades a year. It also cannot wait two weeks or take a snapshot by itself.

# Upgrade PostgreSQL from 18 to 19 in place

The general way to a new major version, written and drilled with 18 and 19. **No cluster needs it
now:** test and prod start on 19 ([decision](../databases.md#postgresql-19-in-prod)), so S2.11 is not
applicable. For a later step, for example from 19 to 20, read the numbers one higher.

The operator runs `pg_upgrade` when the major version of the image changes. The services are down
until it has finished. No restore crosses the upgrade: a time before it needs the image and the
archive of 18.

## Before

1. The new version is released, CloudNativePG supports it, and the owner has decided to take it.
2. The same upgrade has passed with the same images outside prod. Test starts on 19 and cannot go
   back to 18, so use a throwaway cluster that starts on 18, as in the
   [drill](../../specs/issue-328-databases-spike/drill-record.md).
3. A [restore drill](postgres-restore.md) of the newest state has passed today.
4. A base backup of 18 is completed, and no alert `DatabaseArchiveLag` is firing. The way back
   needs both.
5. The owner has approved the time. Tell the users of the services.
6. The services have stopped writing two minutes before the merge. The last seconds of 18 do not
   reach its archive: the upgrade keeps them, but the way back from `pg-18` does not have them. A
   segment leaves after at most one minute (`archive_timeout`).

## Upgrade

One pull request with:

- `cluster.image` (`tag`, `digest`) of 19 in `values-<env>.yaml`;
- `backup.schedule` about one hour after the merge, because version 19 has no backup until then;
- in `platform/versions.yaml` the pin of 19 next to the one of 18, and the digest of the chart. The
  pin of 18 stays, because the way back needs it.

After the merge the operator stops the instances, upgrades the primary and makes the standbys new.

## After

1. The cluster is Ready, and every service answers its readiness probe.
2. The first base backup in the archive `pg-19` is completed. Until then there is no way to
   restore anything written after the upgrade.
3. A restore drill of the newest state passes. `kubectl get backup` does not list the backups of
   18 any more; their files are still in `pg-18`.
4. Put `backup.schedule` back.
5. Delete the archive `pg-18` by hand after the retention time; nothing expires it. Then remove the
   pin of 18.

## Way back

If `pg_upgrade` itself fails, the operator leaves the data of 18 in place: set the image back to
18. If a check fails after 19 has started, there is no way back in place. Restore the last time
before the upgrade from `pg-18` ([Real loss](postgres-restore.md#real-loss)); everything written
since then is lost. So check quickly, and tell the owner first.

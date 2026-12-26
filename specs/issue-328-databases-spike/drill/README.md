# Drill of the databases add-on

Working material for stories S2.8, S2.9, S2.10, S22.1, S36.43 and the test part of S38.6. It is
not part of the CI. Before a pull request, move what should stay into `scripts/` with tests, or
delete this folder; the results go into `../drill-record.md`.

```bash
HELM=helm bash specs/issue-328-databases-spike/drill/drill.sh 2>&1 | tee /tmp/drill.log
```

It makes one k3d node (k3s v1.34.13), a local S3 store and keys for this run only, takes the chart
from the working tree with `values-test.yaml`, and deletes everything at the end. It needs about
4 GB of memory and 3 GB of disk, and it stops below 6.1 GB of free disk. `DRILL-DONE` at the end
means that no step stopped; `STOP: <step>` names the one that did.

| Step | Must prove |
| --- | --- |
| A | PostgreSQL 18 starts, the first base backup is `completed`, three databases with 20,000 rows |
| A2 | A backup after many writes waits for a spread checkpoint; with a checkpoint by hand, or `immediateCheckpoint`, it does not |
| B (S36.43) | A line in the log for `create role`, `alter role`, a statement of 700 ms and each login that is let in. The last check must print `False`: no password in the log, also after a password change. `password words` and `SCRAM` must be 0, or show no secret |
| C (S2.9) | The change of the image to 19 upgrades in place, all rows are there, WAL and a new base backup go to `pg-19` |
| D (S22.1) | The newest state is restored and equal to `pg`; the time is the RTO on this computer |
| E (S2.8) | A chosen time: `core` has row 30001 and not 30002, so 20,001 rows |
| F (S22.1) | The same copy compared with `pg`: the Job fails and shows the table that differs |
| G (S2.9) | A time before the upgrade, with the image and archive of 18: `users` has 20,000 rows |
| G2 | How much the archive of 18 misses of the last seconds before the upgrade |
| H (S2.8) | A time before the first backup: `no target backup found`, no silent success |
| I (S2.10) | `preferred` first, then `instances: 2`: a standby streams and goes away again without a lost row. Both at once: Pending, and `pg-1` is not replaced; then the way out |
| J (S38.6) | The only pod is deleted by force under writes: `missing 0`, and the time until writes work again |

The open question of the first run, why the first base backup hung, is answered by step A2 and in
[the record](../drill-record.md): the spread checkpoint, not the store.

`K3D_ARGS` is passed to `k3d cluster create`, for example for the CA of a proxy.

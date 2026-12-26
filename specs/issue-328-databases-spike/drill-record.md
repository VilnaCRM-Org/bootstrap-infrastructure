# Drill record: restore, upgrade and audit log

Run on 2026-12-26 with [`drill.sh`](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/blob/065127197048b961eb6e734531c498c2644245cc/specs/issue-328-databases-spike/drill/drill.sh),
which is kept in the history only: one throwaway k3d node, a local S3 store
with TLS and SSE-C, made-up rows (3 databases of 20,000 rows), `values-test.yaml`, PostgreSQL 18.7 and
19.0, CloudNativePG 1.31.0, plugin-barman-cloud 0.16.0. One run did all steps, 13:18 to 13:37 UTC, and
ended with `DRILL-DONE`. Nothing ran on the real servers or against R2.
The chart was the one of commit `06512719`; [later changes](#changes-after-the-drill) are not in it.

| Step | Proven | Evidence |
| --- | --- | --- |
| A. 18 starts, first base backup | yes | Completed by itself, without a forced checkpoint |
| A2. Why the first backup hung | yes | Same data and store: 220 s as it was, 14 s after a checkpoint by hand, 14 s with `immediateCheckpoint` |
| B. Audit log (S36.43, database part) | yes | One line each for `CREATE ROLE` and `ALTER ROLE`, the slow statement with 702 ms, 708 logins. The password: 0 times, also after its change; the new one works, the old one is refused |
| C. Upgrade 18 to 19 in place (S2.9) | yes | 19 answers after 50 s; 20,000, 20,001 and 20,001 rows as before; WAL and a new base backup in `pg-19` |
| D. Newest state, compared (S22.1) | yes | `PASSED`, 42 s from the change to a proven copy |
| E. A chosen time (S2.8) | yes | `core` has 20,001 rows; `pg` had 20,002 by then |
| F. The same copy, compared | yes | The Job fails and shows `public.items` of `core`: 20,002 against 20,001 |
| G. A time before the upgrade, from `pg-18` | yes | `users` has 20,000 rows |
| G2. The newest state of `pg-18` | gap found | 20,000 of 20,001 rows: the row of the last seconds before the upgrade is missing |
| H. A time before the first backup | yes | `no target backup found` |
| I. Two instances on one node (S2.10) | yes, in another order | `required`: Pending. `preferred` first, then two instances: streaming after 15 s. Back to one, 20,001 rows before and after |
| J. The only pod is deleted by force (S38.6, test) | yes | 437 confirmed rows, 0 missing; writes work again 12 s after the stop |

The times are for a few megabytes on one computer. They are no RTO for prod.

## The first backup that stayed "started"

The cause is the checkpoint, not the store. Without `immediateCheckpoint` the plugin asks for a
normal checkpoint, and PostgreSQL spreads it over 0.9 of `checkpoint_timeout` (5 minutes), so up to
270 s, the 4.5 minutes of the first run. In the trial the server waited in `CheckpointWriteDelay` for
205 of 220 s, while the same store took the backup in 14 s in the two other trials.

## What the drill changed

- **Chart:** `immediateCheckpoint: true` in the ObjectStore.
- **Restore check:** the operator restarts the copy once right after its first answer. The Job failed
  when it read at that moment (run 3). It now runs a statement again, for up to two minutes, when
  the connection fails. A table that cannot be read still fails at once.
- **Restore:** a copy of a time before a change of a password had the old one, and the Job could not
  log in (run 5). The copy now gets the present passwords.
- **Guides:** the order for two instances, the way out when the second is Pending, two minutes
  without writes before the upgrade, and the `Backup` objects that go after it.
- **Script:** it checks the row counts, the lost rows, the logins and the password in the log itself
  and stops on a difference; it waits for a backup by name; it runs without a bind mount for `s3.py`.

## Findings to know

- **A Pending instance blocks the primary.** With `instances: 2` on one node the operator did not
  replace a deleted `pg-1` for as long as the test waited (125, 156 and 187 s in three runs). Without
  the second instance it takes 6 to 12 s. After the way out in
  [In-cluster databases](../../docs/databases.md#scale-out-path) it answered at once.
- **The last seconds before an upgrade are not in `pg-18`.** They are in the upgraded cluster. A row
  was in the archive 39 s after its insert (`archive_timeout` is one minute).
- **18 failed archive commands** are counted after the upgrade. All are from the seconds in which
  the upgrade ran without the plugin; the segment was archived 7 s after the last failure.
- `pg_isready` of the probes causes most of the login lines: 709 of 786 lines in six minutes are
  connection lines. Story S9.3 should drop those in the collector.

## Changes after the drill

The reviews changed the chart afterwards. The drill was not repeated with these changes:

| Change | Tested since |
| --- | --- |
| The checksum of the restore check takes the whole row. Before, a table with a column `t` was compared by that column only | On 2026-12-26 the script ran against two throwaway PostgreSQL 17 servers with TLS and such a table: `PASSED` with equal data, `FAIL` after one changed value |
| The name of the check Job also follows its image and the list of databases | Chart render only |
| The restored copy writes the same audit log as `pg` | Chart tests only |
| `pg_stat_statements.track_utility` is off, so that the view keeps no password | Chart tests only |

The next drill must show an audit line of the copy, and no password in `pg_stat_statements`.

## Not proven

- A time near the end of the retention window (S2.8), and the RTO and RPO on the rehearsal node
  (S22.1).
- Load with k6 during the loss of a pod, and the loss of a Pooler pod (S38.6).
- A test that anybody can repeat with one command: the script is only in the history, and no e2e
  turns the add-on on.

- Nothing with R2, sealed values, real data sizes, or the Contabo nodes; no RTO or RPO for prod.
- Three instances: whether a Pending one also blocks the replacement of a primary when another
  standby can take over.
- The Vector route of the audit log (S9.3), the rest of S36.43.
- The expiry of old backups, and the deletion of `pg-18` by hand.

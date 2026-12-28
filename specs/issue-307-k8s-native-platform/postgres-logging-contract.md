# S36.43: contract for the PostgreSQL logs

What the add-on `databases` ([pull request 905](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/pull/905),
S2.2) must write, and what the log collector (S9.3, `platform/addons/logs`) will then keep. This
is the contract. In test both sides are on; in prod only the database is.

**State on 2026-12-26, with 905 on `main`:** the add-on logs statements above 500 ms, logins and no bind values, as
asked here. **It differs in one point:** it sets `log_statement: ddl` and has no pgaudit, so a role change is logged
with its whole text. [Databases](../../docs/databases.md#audit-log) therefore forbids a password in a statement. The
owner decides whether that is enough or the image with pgaudit comes (decision 11 of the
[state of the logs](edge-logs-status.md)). Open are also `log_disconnections`, `log_min_error_statement` and the route.

"Measured" means a run on 2026-12-25 of the image that 905 pins (PostgreSQL 19.0, `minimal`) and
of its `standard` sibling in a throwaway container, without the operator. Statements about the
operator CloudNativePG come from its documentation and must be checked in the k3d test of 905.

## What the database writes

| Setting | Value | Why |
| --- | --- | --- |
| `log_connections`, `log_disconnections` | `on` | who came from where, and for how long |
| `log_min_duration_statement` | `500ms` | the story asks for 500 ms |
| `log_parameter_max_length`, `log_parameter_max_length_on_error` | `0` | no bind values; 905 has both |
| `log_min_error_statement` | `panic` | without it a refused `CREATE ROLE ... PASSWORD` is logged with its password (measured) |
| `log_statement` | `none`, the default. **Never `ddl` or higher** | it writes the password of a role change in clear text (measured) |
| `pgaudit.log` | `role` | one line for each role change and grant, with `<REDACTED>` in place of the password, also inside a function (measured) |
| `pgaudit.log_parameter`, `pgaudit.log_catalog` | `off` | no values, less noise |

With these settings none of four made-up role passwords was in the log, and each successful role
change had its line. A refused role change has its error line, but no audit line.

**One gap stays: a role change that takes longer than 500 ms**, for example because it waits for a
lock, is also a slow statement, and that line has its text with the password (measured). So:

- whoever sets a password does it in a transaction with
  `SET LOCAL log_min_duration_statement = -1`, or sends a SCRAM verifier and never the password;
- 905 checks what the operator sends when it sets the password of a login, and writes it down. If
  it sends the password itself without that setting, the logins get a verifier in their Secret.

The collector cuts the usual forms of the password out, but the file on the node and
`kubectl logs` would show it.

**The audit lines need another image.** The `minimal` image of 905 has no pgaudit, the `standard`
image has it. The change includes the pin in `platform/versions.yaml` and the chart test of 905
that names the tag. On this machine `standard` takes 935 MB on the disk instead of 357 MB; idle
memory of a server with pgaudit was 45 MiB. The operator loads the library when a `pgaudit.*`
parameter is set. Without pgaudit there is no safe way to log a role change, so then that
criterion stays open.

## What the collector keeps

The operator prints each line as JSON with `logger` `postgres` or `pgaudit` and the fields of
PostgreSQL under `record`. The route takes only lines of the namespace `databases`, container
`postgres`, as kind `database`, and only these fields:

| Line | Fields | Hot store | Archive |
| --- | --- | --- | --- |
| Connection, disconnection | time, user, database, session id, network of the client (`10.42.x.x`) | yes | yes |
| Role change | the same, command (`ALTER ROLE`), statement as pgaudit prints it | yes | yes |
| Slow statement | the same, duration, query id, command. **Not the text**: a value that a service writes into a statement is in it (measured) | yes | yes |
| Everything else, for example errors | the ordinary program line, with its redaction | yes | no |

The query id leads to the text without values in `pg_stat_statements`, which 905 tracks.

Pods connect often, and the Pooler keeps connections open, so the number of connection lines
follows restarts and not requests. The probes of the operator could add lines; count them in the
k3d test, and leave out what only a probe does.

## Who does what

1. **905:** the settings above, the image with pgaudit, and a k3d test: a role change gives an
   audit line without its password, also when it waits 1 second for a lock; a statement of 600 ms
   gives a line, one of 100 ms none.
2. **This chart, after 905 is merged:** the route as above with cases for `vector test` taken from
   real lines of that k3d run, and `database` in the list of archived kinds.
3. Both stay off until their own switch-on order allows it.

Until then the collector sends a line of PostgreSQL only to the hot store, and never its text: the user, the
database, the SQL state, the command, the duration, and the message up to its first colon without what is in
quotes. Statements and the details of errors stay on the node, as [Databases](../../docs/databases.md#audit-log) asks.

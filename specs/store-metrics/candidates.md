# Texts of Kafka and Valkey in `names.csv`

Approved by the owner on 2026-12-31, these 30 texts and a limit of 280 texts instead of 250. They are the rows
`server` of `names.csv` and come from the source of Kafka 4.3.0 and Valkey 9.0.0 (`*` stands for a variable part).
`safe_lines` names a row as the `event` of a record of a broker or Valkey server, with mask 6, and writes nothing of
the line.

| Store | Text | Why it helps |
| --- | --- | --- |
| Kafka | `Error in response for fetch request *` | A follower cannot fetch from a leader: slow or lost broker |
| Kafka | `Error for partition * at offset *` | A replica is stuck on one partition |
| Kafka | `Error while processing data for partition *` | A follower cannot write what it fetched |
| Kafka | `Unexpected error occurred during truncation for *` | A replica cannot join again after a leader change |
| Kafka | `Reset fetch offset for partition * from * to current *` | A follower lost its place; data may be gone |
| Kafka | `Truncate fully and reset fetch offset for partition * from * to the *` | A replica is copied from the start |
| Kafka | `Failed to update ISR to * due to unexpected *. Retrying.` | The controller does not take the change of replicas |
| Kafka | `The replica state of replica ID:[*] doesn't exist in the leader node*` | Replica and leader disagree |
| Kafka | `Unable to bring up new local leader *` | A partition stays without a leader |
| Kafka | `Unable to start fetching *` | A follower never starts |
| Kafka | `Renouncing the leadership due to a metadata log event*` | The controller loses its quorum, often by a slow node |
| Kafka | `Error processing append operation on partition *` | Writes fail |
| Kafka | `Error processing fetch with max size * from *` | Reads fail |
| Kafka | `Error while writing to highwatermark file in directory *` | The disk fails |
| Kafka | `Stopping serving replicas in dir * with uuid * because the log directory has failed.` | A volume is lost |
| Kafka | `Unable to start acceptor for *` | No client can connect |
| Valkey | `PRIMARY timeout: no data nor PING received...` | The replica loses the primary: CPU or network |
| Valkey | `Timeout connecting to the PRIMARY...` | The replica cannot reach the primary |
| Valkey | `Connection with primary lost` | Replication broke |
| Valkey | `Primary did not reply to PSYNC, will try later` | The primary is too busy to answer |
| Valkey | `Asynchronous AOF fsync is taking too long (disk is busy?). *` | A slow disk delays writes |
| Valkey | `Can't save in background: fork: *` | No memory for a snapshot |
| Valkey | `Background saving error` | The last snapshot failed |
| Valkey | `Background AOF rewrite terminated with error` | The append file grows without end |
| Valkey | `BGSAVE for replication failed` | A replica cannot be copied |
| Valkey | `SYNC failed. BGSAVE child returned an error` | The same, seen by the replica's wait |
| Valkey | `Short read or OOM loading DB. Unrecoverable error, aborting now.` | The pod cannot start: broken file or memory |
| Valkey | `Fatal error loading the DB, check server logs. Exiting.` | The pod cannot start |
| Valkey | `Over client maxmemory after evicting all evictable clients` | Clients use more memory than allowed |
| Valkey | `Error accepting a client connection: *` | A TLS connection that fails. Probably the steady warnings of all pods, from our own TCP probe; the address behind the text is not written |

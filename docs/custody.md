# Custody: copies for two custodians

Issues [#766](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/766) (S39.6),
[#769](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/769) (S39.9) and
[#395](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/395) (S1.14). If GitHub, or the owner's password store, is gone, two
things must survive: the Pulumi state and the sealing keys. Both get a copy in R2 that opens only with the private key of one of two
custodians. **Off until the owner names them.**

| Copy | Bucket | Written |
| --- | --- | --- |
| State of `test` and `prod`, with the passphrase that opens it | `pulumi-state-backup` | Every night, by [Contabo State Backup](../.github/workflows/contabo-state-backup.yml) |
| Sealing key of each cluster | `key-escrow`, which never deletes | Once for each key, by the owner |

**A custodian can read every secret of the clusters.** Choose two persons who may.

## Switch it on

1. Each custodian makes a key on an own computer with [age](https://github.com/FiloSottile/age), and keeps the file offline. Only the line
   `public key: age1...` leaves the computer:

   ```bash
   age-keygen -o custodian.txt
   ```

2. Pull request: both names and public keys in `pulumi/clusters/custodians.json`. Compare each key with its owner by voice before the merge,
   because a swapped key gives a stranger all secrets.

   ```json
   {"custodians": [{"name": "<name>", "recipient": "age1..."}, {"name": "<name>", "recipient": "age1..."}]}
   ```

3. Tokens: step 2 of [Backup copy](backup-copy.md#switch-it-on). It is the same switch.
4. Set the repository variable `STATE_COPY_ENABLED` to `true`, and start **Contabo State Backup** by hand. The job "Store the exports for the
   custodians" must be green.
5. The sealing keys: the drill [`sealing-escrow`](runbooks/live-drills.md#sealing-escrow), then the same for prod. Write the fingerprint into
   the [custody record](cluster-secrets.md#custody-record).

Way back: set the variable to anything else. An object in `key-escrow` can never be deleted.

## Every month

The drill [`state-restore`](runbooks/live-drills.md#state-restore). It fails when the newest copy is older than 24 hours or its checksum
is wrong. The nightly job makes the same two checks and opens the issue "Contabo state backup failed or is stale".

## In an emergency

- **The state is lost:** `state-drill` proves that the copy is good. Then restore it for real as
  [Restore a stack](state-backend.md#restore-a-stack-from-the-daily-export) says. To get the files, open the newest object of the stack:
  `age -d -i custodian.txt <object>` gives a JSON text with `export` (the `.json.gpg` file in base64) and `passphrase`. **Do this only
  on a trusted computer, and never with the screen shared.**
- **The sealing key is lost:** `escrow-open` writes a new offline bundle. Then
  [store it again](cluster-secrets.md#owner-commands) for the reinstall. The new cluster opens the old sealed secrets.
- **A custodian leaves:** a new pull request with the new key. The old copies still open with the old key, so rotate the passphrase and the
  sealing keys ([rotation](cluster-secrets.md#rotation)).

## What is proven

On 2026-12-25, in a container, with real Pulumi, gpg, `age` and an S3 server: a stack with a secret went through all steps and came back equal,
a stranger's key opened nothing, and a sealing key came back with the same fingerprint. **Only the live drills can prove** the real tokens and
the preview without a difference.

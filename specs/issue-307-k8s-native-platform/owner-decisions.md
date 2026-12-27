# Decisions of the owner of 2026-12-27

They replace what older pages of this folder say. The earlier decisions are in the status pages, for example
[Hosting and recovery](hosting-recovery-status.md#decisions-of-the-owner).

## One custodian

**The owner alone keeps the recovery keys.** The plan asked for two persons (FR-38, NFR-12, H7).

- **Accepted risk:** when the owner is not available, or has lost the key and its passphrases, **nobody can restore** (R65): not the Pulumi
  state from R2, not the sealing keys, and so no sealed secret on a new cluster.
- **To make this less likely:** two offline copies of each key file and each bundle, on two media in two different places, and the
  passphrases on paper, apart from both. This helps against a fire or a broken disk, not against the absence of the owner.
- **Way back:** a second person can be added at any time with a pull request ([Custody](../../docs/custody.md#a-second-custodian)). Only
  copies written after it open for that person.

**Not decided:** FR-72 and the risks R14 and R66 also ask that two people hold the recovery codes of the accounts (Contabo, Cloudflare,
GitHub, Pulumi) and the root tokens. The answer of the owner was about the recovery keys, so these texts stay until the owner says otherwise.

## Dropped stories

| Story | Why |
| --- | --- |
| S36.33 Pulumi runner image moves to GHCR | It exists only to remove ECR. The AWS accounts are gone, and no workflow uses a private image |
| S36.41 Reviewer gate on prod promotion | The owner chose automatic promotion. The soak, the canary and the watch of prod stay |
| S37.14 Version-level A/B for the frontends | Experiments with flags do it for one feature ([reasons](e37-proposed-drops.md#1-s3714-version-level-ab-for-the-frontends)) |

Their rows PM-204, PM-73 and PM-269 of the [parity matrix](parity-matrix.md) are accepted exceptions. The owner still signs the
matrix as a whole (S0.13).

## Custom fields leave this migration

E35 (S35.1 to S35.4, FR-68), fields that each customer defines in core-service, is a product feature. It goes on in
`VilnaCRM-Org/core-service#400`, and nothing here waits for it. In the register its stories are "dropped", which means only: not part of
this migration.

## Backups of the databases

Only open-source and efficient tools. **Barman stays**, as the plugin of CloudNativePG ([Databases](../../docs/databases.md)); pgBackRest is
not used. This closes S31.5 and OQ-PLUGIN. Barman is written in Python, so it is a recorded exception from the language policy, as ADR-3 asks.

## Drills on test: proposed, not confirmed

**Proposed:** Saturday 2 January 2027, 10:00 to 14:00 (Asia/Tbilisi), for the drills 1 to 8 of
[Live drills](../../docs/runbooks/live-drills.md). The owner has not confirmed it. The bundle #948 is on `main` since 2026-12-27; the drills
must come before test holds data in its databases, because `rebuild` wipes the server.

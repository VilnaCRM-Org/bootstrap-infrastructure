# Brief: S1.5 R2 buckets and protection (issue 386)

## Problem

S1.8 (PR 794) cannot run its first k3s reinstall: the etcd snapshot buckets do
not exist, and nothing provides the etcd S3 keys. The platform's other R2
buckets (FR-108) do not exist either, and nothing stops a pull request from
replacing a bucket.

## Outcome

- The `contabo-clusters` project declares the eight R2 buckets of FR-108, with
  `protect` and `retainOnDelete`, an abort-multipart lifecycle rule, and bucket
  lock on `log-archive`, `backups-copy-locked` and `key-escrow`.
- The `/pulumi` pre-apply guard refuses delete, replace and discard of any
  bucket, lifecycle or lock, any lock update, and any bucket created without
  `protect` and `retainOnDelete`.
- The owner-run `state-backend` stack mints the scoped tokens the CI and k3s
  need, and writes them as GitHub secrets. No human creates a token by hand.
- Applies run only through `/pulumi test|prod preview|up`.

## Out of scope

- Cloudflare zones, records and the tunnel token (S39.3, S3.x, S1.4).
- pg, log and copy writer keys (their consumer stories, E14/E31/E36).
- The scheduled stack export into `pulumi-state-backup` (E39, ADR-49).
- Any `/pulumi … up` run and any owner-local apply (owner actions).

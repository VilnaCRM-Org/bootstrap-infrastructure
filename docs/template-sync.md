# Template sync and the rules for services

## What a sync must leave alone

A service gets updates of its template through `actions-template-sync`. The values, the released
version and the sealed Secrets belong to the service (S7.13, issue 456). `.templatesyncignore` protects
them:

```text
:(glob)**/values-*.yaml
:(glob)**/release.yaml
:(glob)**/sealed/**
```

**The lines are git pathspecs, not rules of `.gitignore`.** `values-*.yaml` or `release.yaml` alone
matches only at the root of the repository, so `deploy/chart/release.yaml` would be overwritten. The
real script of the pinned action showed this in a local sandbox on 2026-12-23: with the short names it
overwrote all three kinds of files, with the lines above none, and the chart was updated both times.
The same run on GitHub is S12.6.

The action always keeps the `.templatesyncignore` that the service has. **So a service that exists
already never gets these lines by a sync:** copy the file by hand once. A second file
`.github/.templatesyncignore` would replace it.

## The workflow for services

`service-rules.yml` checks each pull request of a service:

- A dependency on the SDK of AWS fails (S23.5): a service must run on any cluster and use a neutral
  S3 client.
- A sync (label `template_sync` or branch `chore/template_sync…`) that changes a protected file, or
  a missing line in `.templatesyncignore`, fails.

It runs nothing of the pull request. The caller in the service, with a commit of this repository:

```yaml
name: service-rules
on:
  pull_request:
permissions: {}
jobs:
  rules:
    permissions:
      contents: read
    uses: VilnaCRM-Org/bootstrap-infrastructure/.github/workflows/service-rules.yml@<40-hex commit SHA>
```

No service calls it yet. `scripts/cloud_sdk_gate.py` found nothing in the website on 2026-12-23.

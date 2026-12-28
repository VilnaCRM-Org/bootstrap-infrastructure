# Promotion of the platform

**Off.** Argo CD of test and Argo CD of prod both follow `main` of this repository. A merged
change of `platform/` reaches both at once. This page describes another model (S4.6, S8.10,
FR-28), which the owner did not choose for now. Nothing calls `scripts/platform_promotion.py` today.

## The model

| | Test | Prod |
| --- | --- | --- |
| Follows | `main` | The branch `deploy/prod` of this repository |
| Gets a change | After the merge | After 24 hours in test, when somebody moves the branch |

A move of `deploy/prod` needs:

- a soak record of exactly this commit: 24 hours in test, last looked at within the last hour;
- every service that runs in test is `Healthy` there, also looked at within the last hour;
- no promotion of a service that was requested before. The later one waits, whichever it is.

## The soak record

```yaml
commit: 0123456789abcdef0123456789abcdef01234567
since: 2027-01-10T08:00:00Z    # test has run this commit without a break since then
seen: 2027-01-11T09:00:00Z     # the last look
consumers:
  - {rollout: website-test/website, phase: Healthy, seen: 2027-01-11T09:00:00Z}
  - {rollout: crm-test/crm, phase: Healthy, seen: 2027-01-11T09:00:00Z}
```

The list of services comes from `platform/tenancy/tenants/`. A missing one stops the move.

```bash
python scripts/platform_promotion.py check-record --record soak.yaml --commit <sha>
```

`decide` also takes `--promotions`, a list of `{name, requested}` with one entry `platform`.

## What prod would change

This prints the new revision of the root Application and the patches of the ApplicationSets.
It writes nothing:

```bash
python scripts/platform_promotion.py render
```

## Before it can be switched on

1. The owner agrees. **Decided on 2026-12-27: not now.** With two services and one maintainer, a second
   branch means a second step for each security fix of the platform. Look again before the first
   service with data runs in prod.
2. `deploy/prod` exists, and rulesets let only the release App move it, always forward, as in the services.
3. A workflow writes the record from what it sees in test, not a person. It starts `since` again when a
   service was unhealthy in between, because the record holds only the last state.
4. `promote.yml` of the services asks the same question, or a service would not wait for the platform.
5. `scripts/platform_tree.py` accepts the other revision; today it refuses it (PT012 and the root checks).
6. The new root of prod is applied once by hand, because the root Application does not manage itself.

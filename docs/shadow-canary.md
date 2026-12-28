# Shadow canary

A new version first runs as one pod that no visitor reaches. Only requests with a valid shadow token get to it. The
browser and API tests of the service run against this pod through the public host. Only when they pass does the canary
get its first visitors (S37.4 to S37.7).

**Everything here is off.** No token exists, no plugin image is published, and no service has
the caller of `deployed-verify.yml` yet ([Test gates](test-gates.md#suites-against-the-deployed-site-s373-s362-s365)). [Switch it on](#switch-it-on) has the order. What was tried in a cluster is in the
[capability record](../specs/issue-307-k8s-native-platform/shadow-canary-capabilities.md).

## How a release runs

| Step | What happens |
| --- | --- |
| 1 | The canary gets one pod, and still no visitor |
| 2 | The analysis `shadow-verify` runs two checks. Both must pass |
| 3 | The canary grows for its first weight, and only then gets it. The usual steps of `canary.steps` follow |

The two checks:

- `github-verify`: the plugin of [`components/github-verify`](../components/github-verify/README.md) starts
  `deployed-verify.yml` in the repository of the service and waits for its result. A failed run aborts the release. When
  GitHub cannot be asked, the release pauses. After 60 minutes `inconclusive-reaper` aborts it.
- `smoke`: a Job in the cluster requests a few paths of the canary and compares status, text and headers. It does not
  need GitHub.

An abort leaves all visitors on the old version, because they never left it.

In prod the [promotion](service-release.md) does the rest (FR-47): the new commit never answers on the public host, so
after an hour the promotion counts as failed. It opens the `hold-prod` issue, puts the release before back into `deploy/prod`,
and does not promote this commit again. In test nothing is put back: fix the code and release again.

The time of the verification counts for the limit of 40 minutes that the
[promotion to prod](service-release.md) sets. The chart adds up to 20 minutes, so the other steps need at most 20.

## Headers

| Header | Value | Without a valid token |
| --- | --- | --- |
| `x-vilna-shadow` | Shadow token | 403 |
| `x-vilna-synthetic` | Synthetic token. The request goes to the old version and is not counted as a visitor | 403 |
| `x-vilna-shadow-verified`, `x-vilna-variant` | Never accepted from outside | Removed |

An empty header counts as no header: it is removed, and the visitor gets the usual version.
A request with both tokens goes to the new version. While no canary runs, a valid shadow token reaches the old version.

## Parts

```text
request -> Traefik -> route <name>-shadow -> Middleware shadow-guard    -> canary pod
                                                  | asks
                                                  v
                                            Deployment shadow-guard (namespace edge)
```

- The guard is a second Traefik without any access to the Kubernetes API. It has one route for each accepted token and
  answers 200, or 403. Its only input is the Secret `shadow-guard`, which is mounted as a file, so a new token needs no
  restart.
- When the guard is down, only requests with one of the two headers fail. Visitors do not pass it.
- The answers of the two routes carry `Cache-Control: no-store`, a refusal of the guard too.
- Only pods of Traefik may reach the guard, and the guard may reach nothing.
- `<name>-shadow` and `<name>-qa` are normal HTTPRoutes of the chart. Argo Rollouts does not change them, so Argo CD
  needs no exception for them.

## Tokens

| Name in `shadow.tokens` | Holder | Class | Where the holder keeps it |
| --- | --- | --- | --- |
| `verify-shadow` | The verification workflow | shadow | Secret `VERIFY_SHADOW_TOKEN` of the environments `deployed-verify` (test) and `deployed-verify-prod` in each service repository |
| `qa-agents-shadow` | The QA agents | shadow | Secret `QA_SHADOW_TOKEN` (prod: `QA_SHADOW_TOKEN_PROD`) of the environment `qa-agents` in `qa-hooks` |
| `qa-agents-synthetic` | The QA agents | synthetic | Secret `QA_SYNTHETIC_TOKEN` (prod: `QA_SYNTHETIC_TOKEN_PROD`) of the environment `qa-agents` in `qa-hooks` |

A token is 64 lowercase hexadecimal characters. Test and prod have different tokens. Each has the fields `current` and
`previous`; both are accepted. The sealed template refuses a value of another form, so the guard never gets a broken
file.

### Create

The first token comes from a maintainer with access to the cluster, on their own computer. No session does it. The value
appears in no command line, no chat and no file in Git.

1. Create a value and keep it in a file that only you can read:

   ```bash
   (umask 077 && openssl rand -hex 32 | tr -d '\n' > verify-shadow.token)
   ```

2. Seal it for exactly this Secret. `<cert.pem>` is the public certificate of the environment
   ([cluster secrets](cluster-secrets.md)). The old value of a rotation needs no new seal:

   ```bash
   kubeseal --raw --cert <cert.pem> --namespace edge --name shadow-guard --from-file=verify-shadow.token
   ```

3. Give the holder the same value. `gh` reads it from the file. For the token of prod write `--env deployed-verify-prod`:

   ```bash
   gh secret set VERIFY_SHADOW_TOKEN --repo VilnaCRM-Org/website --env deployed-verify < verify-shadow.token
   ```

4. Put only the ciphertext into `shadow.tokens.verify-shadow.current` of `platform/addons/edge/values-<env>.yaml`, and
   the date into `rules.shadowTokens` of the add-on `observability`. The check refuses a token without a date.
5. Delete the file.

### Rotate

At least every 30 days. The alert `ShadowTokenAging` fires after 23 days, `ShadowTokenTooOld` after 30.

1. Create a new value as above.
2. In one pull request: move the ciphertext of `current` to `previous`, put the new one into `current`, and change the
   date. The digests of `edge` and `observability` in `platform/versions.yaml` change with it; PV008 prints them.
3. When Argo CD has synced, wait two minutes. A node needs up to 90 seconds to renew the file of the guard.
4. Give the holder the new value.
5. After 24 hours empty `previous` in a second pull request.

No release, route or chart of a service changes. The rehearsal showed this without a restart of any pod.

### Rotate with the workflow

`shadow-token-rotation.yml` does the steps above. **It is off**, because the App that it needs does not exist.

1. Start it with the mode `rotate`, one token and one environment. A reviewer approves the run.
2. It opens a pull request with the ciphertext, the date and the digests. **Merge it within 35 minutes.** The run waits.
3. When the guard accepts the new value, the run gives it to the holder. Before that the holder keeps the old one, which
   stays valid. So a run that stops breaks nothing.
4. On the second day after start the mode `retire`. It opens the pull request that empties `previous`.

If the run fails after the merge, start the mode `repeat`, **and only then**, because it ends the newest value: the lost value is replaced, and the one of the holder stays valid.
With several holders (`verify-shadow` can have `website` and `crm`) the run may stop between them. Then the first one has the new
value, which `repeat` ends: its checks get 403 until this run gives it the next value. So start it at once, and not
during a release.
Every day at 06:41 UTC the workflow also fails when a token is older than 30 days, and an issue opens.

The value is only in the memory of the run. GitHub hides it in the log. It is in no file, no summary and no pull request.

**Before it can work:**

- Each token stands on one line of `values-<env>.yaml`: `verify-shadow: {current: "...", previous: "..."}`.
- GitHub runners get an answer from the site. Cloudflare answers them with 403 today
  ([issue 549 of the website](https://github.com/VilnaCRM-Org/website/issues/549)). Then the run waits for the guard
  until it gives up, and the holder gets nothing. Until this is solved, rotate by hand.
- An owner of the organisation creates the App, as [QA hooks](qa-hooks.md#create-the-apps) shows for the others:

  | What | Value |
  | --- | --- |
  | Permissions | Contents write, pull requests write, environments write |
  | Installed on | This repository, `website`, `crm` and `qa-hooks` |
  | Client ID | Variable `TOKEN_ROTATION_APP_CLIENT_ID` of this repository |
  | Private key | Secret `TOKEN_ROTATION_APP_PRIVATE_KEY` of the environment `shadow-token-rotation`, nowhere else |

- Before the key is stored, the environment `shadow-token-rotation` admits only the branch `main`, has one required
  reviewer and prevents self-review. On 2026-12-23 it had the reviewer and no branch rule.
- The variables `SEALING_CERT_PEM_TEST` and `SEALING_CERT_PEM_PROD` hold the public certificates. The run compares each
  with the fingerprint in the repository. Then set `SHADOW_TOKEN_ROTATION_ENABLED` to `true`.

The App can write the secrets of every environment of these repositories. So its key is worth as much as they are.

### Revoke

- **`verify-shadow`:** put a **new** value into `current` and empty `previous`. The guard does not render without this
  token. Give the holder the new value.
- **The others:** empty `current` and `previous`, and remove the date. Then remove the secret of the holder.

The pull request needs the new digest of `edge` in `platform/versions.yaml`, and of `observability` if a date changes. Else
CI is red and the token stays valid. Get both before you open it, on your own computer:

```bash
make test-platform-versions
```

After the sync, and at most 90 seconds, the old value gets 403. The other tokens keep working.

**Check it.** A new value of a wrong form makes the sealed template fail, and then the old Secret stays. So send one
request with the old value: it must get 403. And the SealedSecret `shadow-guard` must have the condition `Synced`.

## Switch it on

Test first. Prod only after a good and a bad release were seen in test. Each step is one pull request that the owner
merges. Where a step names several files, they belong together: the checks refuse one without the others.

Three things go into the same pull request, or CI is red:

- **The chart digest.** Every change under `platform/addons/<name>`, also a new ciphertext or date, needs the new digest
  in [`platform/versions.yaml`](platform-versions.md). The check PV008 prints it.
- **The tests that compare the committed values.** Change what they expect, and nothing else. A rehearsal of steps 2 to 7
  in a copy for test needed these: the cases of `platform/addons/sealed-secrets/tests` for test and for the list of
  namespaces (step 2), `test_check_renders_both_environments_enabled` in `tests/unit/test_platform_edge.py` (step 3), the
  recorded render of the tenant in `tests/fixtures/platform/tenancy/render/pass` (step 4), and in step 7 the `matchConditions` in
  `platform/addons/admission-policies/tests` and
  `test_only_the_disposable_clusters_admit_the_images_of_the_e2e` in `tests/unit/test_platform_admission.py`.
- **The RBAC and the projects**, where a step names them.

1. **Before the start.** The [caller](examples/deployed-verify.yml) of `deployed-verify.yml` runs in the service
   repository. **A red run aborts the release**, so all of this must be true first:
   - `DEPLOYED_VERIFY_ENABLED` is `true` there, and the caller is a copy of the example: its `run-name`, its guard with
     `vilna-dispatch[bot]` and its `shadow` belong to the contract;
   - each of its suites has a target with the end `-shadow` that sends the token
     ([why](test-gates.md#suites-against-the-deployed-site-s373-s362-s365));
   - Cloudflare lets the runners of GitHub reach the site. Today they get 403, and every run would be red;
   - the environments `deployed-verify` and `deployed-verify-prod` each hold the token of their own cluster. The other
     one gets 403.

   And the owner has created the App `vilna-dispatch`. The image `github-verify` is published and
   signed. Version 0.12.0 of the library chart is published ([how](service-publish.md)).
2. **Sealed Secrets for `edge`.** Do step 1 of the [switch-on order](platform-tree.md#switch-on-order) first, if it is
   off. Then add `edge` in one pull request to
   - `ADDON_EXTRA_NAMESPACES["sealed-secrets"]` in `scripts/platform_tree.py`, a code change with a review,
   - `destinations` in `platform/projects/addon-sealed-secrets.yaml`,
   - `sealed-secrets.additionalNamespaces` in `platform/addons/sealed-secrets/values.yaml`,
   - the lists in `platform/rbac/sealed-secrets.yaml`.

   Do the same for the namespace of the Argo Rollouts controller, and then follow "Switch on" in
   [`components/github-verify`](../components/github-verify/README.md).
3. **Guard.** Seal the tokens. All of this is one pull request:
   - the kind `SealedSecret` in `platform/projects/addon-edge.yaml`;
   - the rule of `templates/rbac.yaml` for `traefik.io` in `platform/rbac/edge.yaml`. There `local` is a copy of `test`,
     and `prod` uses the list `watch-rules` of `test`. So first give each of the three its own list;
   - the date of each token in `rules.shadowTokens` of the add-on `observability`;
   - in `platform/addons/edge/values-<env>.yaml`:

   ```yaml
   shadow:
     enabled: true
     namespaces: [website-test]
     tokens:
       verify-shadow: {current: "<ciphertext>"}
   traefik:
     # Exactly this one argument. The render refuses another list.
     additionalArguments: [--providers.kubernetescrd.disableClusterScopeResources=true]
     providers:
       kubernetesCRD:
         enabled: true
         namespaces: [website-test]
         crossProviderNamespaces: [""]
   ```

   `platform/addons/edge/tests/values/shadow.yaml` has all fields that Traefik needs. Traefik restarts once in this
   step, see [Restart Traefik](edge.md#restart-traefik).
4. **Namespace.** `shadow: {test: true, prod: false}` in `platform/tenancy/tenants/<name>.yaml`, and the projects anew
   with `platform_tenancy.py projects --write`. The namespace gets the two Middlewares.
5. **Metrics.** `shadow: true` for the service in the add-on `observability`. Tests are then counted apart from visitors.
6. **Cloudflare.** Add a cache rule that bypasses the cache for every request with one of the two headers. The routes
   answer `no-store`, but only the rule stops an answer that is **already** in the cache. Without it a test could see the
   old version. A zone has only one ruleset for the cache of requests: `edgeCdn` in `pulumi/clusters/_edge_cdn.py`. So this
   is one more rule there, the last one, never a second ruleset:

   ```text
   any(http.request.headers["x-vilna-shadow"][*] ne "") or any(http.request.headers["x-vilna-synthetic"][*] ne "")
   ```

   with `cache: false`. The rule has not run at Cloudflare. Add it to the pre-apply guard too, which allows only the exact
   rules.
7. **Admission.** Add the namespace to `images.smokeNamespaces` in `platform/addons/admission-policies/values-<env>.yaml`,
   for example `smokeNamespaces: [website-test]`. Else the cluster refuses the smoke Job and the release is aborted
   ([Admission policies](admission-policies.md#the-smoke-job-of-the-shadow-canary)).
8. **Service.** Pin version 0.12.0 of the library chart, the older ones refuse these values. Time the suites first: the
   plugin waits `verify.deadlineMinutes`, 20 by default, and **a later answer aborts the release**. The workflow runs three
   suites at a time. If they need longer, name fewer suites in the caller or raise the deadline. Then in the values of
   the service:

   ```yaml
   vilna-service:
     canary:
       shadow:
         enabled: true
         route: static
         verify: {repository: VilnaCRM-Org/website}
         smoke: {content: "a text that every version has"}
   ```

   [The chart](vilna-service-chart.md#shadow-canary-s377) lists all values.
9. **Look.** Release a good version, and then one whose smoke text is missing. The second must end as `Degraded`, and
   the old version must serve everybody.

To switch off, take the steps back in the opposite order, the service first. A route whose Middleware is missing
answers with an error, for the tests only.

## Search for a leaked token

After the first verification, and after every change of a report or a trace. A maintainer runs it with the value in a
file, never in the command line. It also looks into zip and gzip files and for the value in base64. It prints only the
names of files:

```bash
python3 scripts/synthetic_check.py leaks --token-file verify-shadow.token <folder with logs, HAR files, traces and reports>
```

Expected: `nothing found`. Collect the logs of Traefik, of the guard and of the service, the artifacts of the run and the
texts of the issues of `qa-finding`. A hit is a leak: revoke the token first, then find the cause.

Traefik keeps no access log and sends no traces today. The access log that [Edge and logs](edge-and-logs.md) prepares drops every
header that is not on its list, so also these. Whoever turns traces on must first make sure that they drop them too.

## The host `api`

`api.<domain>` leads to the gateway, today only in test and for the team ([The host api](cloudflare-access.md#the-host-api)).
A shadow of it is not built (S37.8). This is the contract for the repositories of the
backend:

| Host | Who checks the token | Where a valid request goes |
| --- | --- | --- |
| `shadow-api.<domain>` | The guard of the edge, as for the website | The canary Service of `api-gateway-service` |
| `api.<domain>` | `api-gateway-service` itself | The canary Service of the backend that the route names |

- The gateway accepts `current` and `previous`, compares in constant time, and answers 403 for everything else.
- It removes all headers with `x-vilna-` before it forwards a request, with and without a token.
- Every answer to a request with a token has `Cache-Control: no-store`.
- `shadow-api` is a proxied record of the tunnel with a cache rule for "bypass". It comes with the records of S3.7.

When the gateway has it, check it from outside. Until now this ran only against stand-ins:

```bash
python3 scripts/gateway_conformance.py shadow --environment test --path /health --token-file verify-shadow.token
```

From outside this works in prod only. In test `shadow-api` has no name, and `api` asks for a login
([The host api](cloudflare-access.md#the-host-api)); do not loosen either for this check. S37.8 has to decide its way into test.

It does not see which version answers: compare the digest that the health page reports.

Until this exists, a service behind the gateway cannot switch the shadow canary on: VS22 asks for a route of its own at
the edge.

## Limits

- **The first release** of a service has no old version. Argo Rollouts then skips all steps, the verification too.
- The guard holds the tokens as plain text in memory and in its Secret, like every service with a password. Traefik at
  the edge may read the Secrets of its namespace, so it can read this one too.
- All tokens of a class open the canaries of all services in that environment.
- The smoke Job talks to the canary Service directly. The path through Cloudflare is tested by `deployed-verify.yml`
  only.
- The smoke Job runs once, before the first visitor, and not again at the later weights. There the usual analysis of
  the real traffic judges the version. This departs from S37.6 and ADR-38.
- The weights after the verification are those of `canary.steps` of the service, not the 5, 25 and 50 of S37.6.
- The age of a token is an alert after 23 and 30 days, and the daily check of the workflow fails after 30. The
  [register](registers/secret-rotation.json) of S36.36 has an entry for `VERIFY_SHADOW_TOKEN` and for the four tokens of
  `qa-hooks`, with the class `planned`: set `month-token` and the date when a token is made.
- The traffic of the tests is **not** part of the canary analysis: a few test requests must not hide or cause a wrong
  error rate of visitors. The result of the tests counts through `github-verify`. This departs from S37.16.
- `promote.yml` refuses a release that has the shadow canary on in prod and not in test.
- An abort in test sets no status on the commit: S8.8 dropped it. The alert `CanaryNeedsAttention` fires after 15 minutes
  and goes to [Slack](observability.md#slack).
- S37.6 also wants the status `deploy/verify` from test. It is built and off: `DEPLOY_STATUS_ENABLED`, and
  `DEPLOYED_VERIFY_REQUIRED` as the gate ([Test gates](test-gates.md)). Until they are on, this rule and the canary that a
  person saw in test are the gate.
- The guard is always asked, also while no canary runs. S37.5 wants the header removed then. A wrong token gets 403 at
  any time, and visitors send none.
- Not tried: Cloudflare in front of the guard, and the plugin against the real GitHub.

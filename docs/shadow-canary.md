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
| `qa-agents-shadow` | The QA agents | shadow | Environment `qa-agents` of the repository `qa-hooks` |
| `qa-agents-synthetic` | The QA agents | synthetic | Environment `qa-agents` of the repository `qa-hooks` |

A token is 64 lowercase hexadecimal characters. Test and prod have different tokens. Each has the fields `current` and
`previous`; both are accepted. The sealed template refuses a value of another form, so the guard never gets a broken
file.

### Create

A maintainer with access to the cluster does this on their own computer. No session and no workflow does it. The value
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

A workflow for this is **not** built. It would have to write secrets into the environments of other repositories. The
existing Apps do not have that right, and a new App is the decision of the owner. The environment
`shadow-token-rotation` of this repository stays reserved for it.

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
   repository, `DEPLOYED_VERIFY_ENABLED` is `true` there, each of its suites has a target with the end `-shadow` that
   sends the token ([why](test-gates.md#suites-against-the-deployed-site-s373-s362-s365)), and the owner has created the App `vilna-dispatch`. The image `github-verify` is published and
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
   old version. This is a new Pulumi change. Put the rule into the ruleset of `pulumi/clusters/_edge_cdn.py`, because a zone has
   one ruleset for each phase, and add it to the pre-apply guard, which allows only the exact rules.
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
file, never in the command line. It prints only the names of files:

```bash
grep -rlFf verify-shadow.token <folder with logs, HAR files, traces and reports>
```

Expected: no output. Collect the logs of Traefik, of the guard and of the service, the artifacts of the run and the
texts of the issues of `qa-finding`. A hit is a leak: revoke the token first, then find the cause.

Traefik keeps no access log and sends no traces today. The access log that [Edge and logs](edge-and-logs.md) prepares drops every
header that is not on its list, so also these. Whoever turns traces on must first make sure that they drop them too.

## The host `api`

`api.<domain>` is not served yet, so nothing is built for it (S37.8). This is the contract for the repositories of the
backend:

| Host | Who checks the token | Where a valid request goes |
| --- | --- | --- |
| `shadow-api.<domain>` | The guard of the edge, as for the website | The canary Service of `api-gateway-service` |
| `api.<domain>` | `api-gateway-service` itself | The canary Service of the backend that the route names |

- The gateway accepts `current` and `previous`, compares in constant time, and answers 403 for everything else.
- It removes all headers with `x-vilna-` before it forwards a request, with and without a token.
- Every answer to a request with a token has `Cache-Control: no-store`.
- `shadow-api` is a proxied record of the tunnel with a cache rule for "bypass". It comes with the records of S3.7.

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
- The age of a token is an alert after 23 and 30 days. The failing check and the entry in the register of S36.36, which
  S37.5 asks for, wait for that register. The dashboard panel of S37.16 is not built: the series exist, and a query shows them.
- The traffic of the tests is **not** part of the canary analysis: a few test requests must not hide or cause a wrong
  error rate of visitors. The result of the tests counts through `github-verify`. This departs from S37.16.
- `promote.yml` refuses a release that has the shadow canary on in prod and not in test.
- S37.6 also wants the status `deploy/verify` from test. It is built and off: `DEPLOY_STATUS_ENABLED`, and
  `DEPLOYED_VERIFY_REQUIRED` as the gate ([Test gates](test-gates.md)). Until they are on, this rule and the canary that a
  person saw in test are the gate.
- The guard is always asked, also while no canary runs. S37.5 wants the header removed then. A wrong token gets 403 at
  any time, and visitors send none.
- Not tried: Cloudflare in front of the guard, the plugin against the real GitHub, a sync of Argo CD during a canary.

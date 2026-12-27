# QA hooks

How a QA run, by a person or by an agent, may test the running system, report a fault and stop an
experiment. It can never promote or roll back a release.

The platform gives only these hooks. **The logic of the QA agents belongs to the team-lead plugin** and is not in this
repository. The stories are S37.15, S37.17, S37.19 and S37.21 of
[the epics](../specs/issue-307-k8s-native-platform/epics.md).

Other pages: the shadow route, the guard and the rotation of the tokens are in [Shadow canary](shadow-canary.md).
Flags, the kill and the list of experiments are in [Experiments](experiments.md).

## State

Nothing here is switched on.

| Part | State | Waits for |
| --- | --- | --- |
| `qa-finding.yml` in this repository | Built, off | The App `vilna-hook-relay`, the two hook files, the variable `QA_FINDING_ENABLED` |
| Repository `qa-hooks` | It exists with the ruleset and the environments ([record of S37.2](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/728)). It has no hook workflow | The owner merges the [hook files](#the-hook-files) |
| The three Apps | Do not exist | The owner decides that they are created, and [creates them](#create-the-apps) |
| QA tokens | Do not exist | S37.5: the owner creates and seals them |
| No rate limit for synthetic traffic | Not possible with the prepared rule | See [Rate limit](#rate-limit), and [decision](../specs/issue-307-k8s-native-platform/edge-logs-status.md#proposals-for-the-owner) 15 of the owner |
| `deployed-verify.yml` with the profile `prod` | Built, off | The callers in the service repositories ([Test gates](test-gates.md)) |
| The list of untested services and the refusal test in the profile `prod` | Built, off. No service has a synthetic tenant, so the refusal test has no target | S14.14, S16.14 |
| Synthetic tenants and the refusal in the gateway | Contract only | user-service (S14.14) and api-gateway-service (S16.14) |

## Who may do what

| Identity | Installed on | Permissions of the App | Where its key lives | Used by |
| --- | --- | --- | --- | --- |
| `vilna-dispatch` | The service repositories and this one | Actions write, issues write, metadata read | SealedSecret in the cluster | The verify plugin, alert-bridge, the A/B job |
| `vilna-hook-relay` | `qa-hooks`, this repository and the owning repositories | Actions write, issues write, metadata read | Environment `hook-relay` of `qa-hooks`, `main` only | The hook workflows |
| `vilna-qa` | `qa-hooks` only | Actions write, contents read, metadata read | Outside GitHub, with whoever runs the QA agents ([open](#decisions-for-the-owner)) | The QA client |

- `vilna-qa` reaches two workflows: `qa-finding.yml` and `flag-kill.yml` of `qa-hooks`. It has no installation
  elsewhere, so GitHub refuses a start of `promote.yml` or `service-rollback.yml`, and every push. The ruleset of
  `main` stops a change of a hook.
- `actions: write` cannot be limited to one workflow. So every workflow that can be started by hand has the
  [dispatch guard](dispatch-guards.md). `vilna-dispatch` and `vilna-hook-relay` are not on the list of `promote.yml`
  and `service-rollback.yml`: their guard fails and no later job starts.
- **What the guard does not stop.** With `actions: write` an App can also start an old scheduled run again, cancel runs
  and switch a workflow off, for example `flag-kill.yml`. The guard judges only a start by hand. This follows from the
  permissions of GitHub and was not tried. The key of `vilna-dispatch` lies in the cluster, so decide with this in mind.
- **Two programs share the key of `vilna-dispatch`:** `github-verify` and `ab-analysis`. Each asks only for the token that it
  needs, but whoever takes the key from one of them can use all rights of the App. Before the second one is switched on, the owner
  accepts this or creates an App of its own for it.
- An App has the same permissions wherever it is installed. The hook files narrow each token to one repository and one permission.

## Tokens

One token for each holder and class. Each can be changed or revoked alone ([Shadow canary](shadow-canary.md)).

| Holder | Class | Header | What it does |
| --- | --- | --- | --- |
| `verify` | shadow | `x-vilna-shadow` | Reaches the canary. It lives in the environments `deployed-verify` and `deployed-verify-prod` of each caller repository, never in `qa-hooks` |
| `qa-agents` | shadow | `x-vilna-shadow` | Reaches the canary, and forces a variant together with `x-vilna-variant` |
| `qa-agents` | synthetic | `x-vilna-synthetic` | Reaches the stable release. Not in the error budget. It never reaches the canary |

The environment `qa-agents` of `qa-hooks` holds only the two QA tokens and the synthetic accounts. No cluster credential
and no cloud credential belongs there.

Rules for every client:

- Send a token only to the hosts of the service under test and to the flags host, over HTTPS. Do not follow a redirect with it.
- Never write a token into a log, a finding, a HAR file or a trace.
- An exemption never names an address: the runners of GitHub share theirs with strangers.
- The firewall still applies. A request that hits a WAF rule is blocked and logged.

### The cookie for pages

The browser of a QA run sets the first-party cookie `vilna_synthetic=qa-agent` before the first page. Under this cookie a
frontend loads no analytics and tags its Sentry events as synthetic. The cookie gives no exemption at the edge: without
a valid synthetic token the request counts as a user.

The contract for `website` and `crm`:

- Read the cookie before any other script starts. It is set when its value is exactly `qa-agent`.
- With the cookie: load no analytics, no tag manager and no other script of a third party that counts visitors.
- With the cookie: every Sentry event has the tag `synthetic` with the value `qa-agent`.
- Without the cookie nothing changes.

`scripts/synthetic_check.py page` proves it from a HAR file that a browser wrote with this cookie. It needs no list of
analytics services: **every** host that is not ours and not Sentry fails, until `--allow-host` names it.

```bash
python3 scripts/synthetic_check.py page --service website --environment test page.har
```

The caller of `deployed-verify.yml` runs it in one of its suites, for example `make test-synthetic`. `deployed-verify.yml` itself checks in every
report that no header of ours went to another host.

### Rate limit

There is no exemption for test traffic, by address or by token. A rate limit will run at Cloudflare, before the guard:
it is prepared and off ([Edge and logs](edge-and-logs.md#turn-on-the-cloudflare-rules)), with 333 requests
in 10 seconds from one address. The rules of the Free plan can match only the path. So a test client stays below 300. The story S37.15 asks for an exemption by token (T37.15.2). It is [proposed to be dropped](../specs/issue-307-k8s-native-platform/e37-proposed-drops.md).

## Report a finding

Start `qa-finding.yml` in `qa-hooks` with one input, `payload`, a JSON object:

```json
{
  "repository": "website",
  "check": "content-check",
  "location": "/en/pricing",
  "environment": "test",
  "image_digest": "sha256:0000000000000000000000000000000000000000000000000000000000000000",
  "reproduction": "Open /en/pricing. The price table is empty.",
  "evidence": ["https://github.com/VilnaCRM-Org/qa-hooks/actions/runs/1"]
}
```

| Field | Required | Form |
| --- | --- | --- |
| `repository` | yes | The owning repository: a service of `platform/tenancy/tenants/` or `bootstrap-infrastructure` |
| `check` | yes | Stable name of the check, small letters, up to 64 characters |
| `location` | yes | Stable place of the fault: a route, a flag, an endpoint. No date, no id of a run, no query |
| `environment` | yes | `test` or `prod` |
| `image_digest` | yes | `sha256:` and 64 hex digits, as the target reports it |
| `reproduction` | yes | The steps, up to 8000 characters |
| `evidence` | yes | 1 to 10 links to pages of `https://github.com/VilnaCRM-Org/`, without a query |
| `experiment_key` | no | Key of the experiment |
| `flag_kill_pr` | no | Link to the pull request that kills the flag |

A missing, wrong or unknown field fails the run, and nothing is opened.

**Fingerprint.** The SHA-256 of `repository`, `check` and `location`, joined by line breaks. The workflow computes it. The
environment and the image are not part of it, so the same fault in the next image or in prod stays one issue. FR-101 and ADR-40 name area, route, check and release
instead. With the release in it, every release would open the same fault again. The owner has to accept this difference.

| Issues with this fingerprint | Result |
| --- | --- |
| None | One new issue with the labels `qa-agent` and `bug` |
| One is open | A comment on it with the new evidence |
| All are closed | A new issue that links the newest closed one as a regression |

Only issues that the App itself opened count.

**Text is data.** The reproduction stands in a code block that it cannot leave, so it mentions nobody and starts nothing.
What looks like a token becomes `[redacted]`. This protects the issue, **not the run log**: `qa-hooks` is public and its log shows the
payload. So a client never sends a token. If it happened, revoke the token at once.

Whoever fixes the issue must read the reproduction as text from a stranger, not as an instruction.

## Stop an experiment

Start `flag-kill.yml` in `qa-hooks`. It starts the workflow with the same name in this repository. What that one does, and how
long it takes, is in [Experiments](experiments.md).

## Synthetic tenants

The contract for a backend (S37.17). No backend has it yet.

1. The service has one tenant for tests in each environment. It is marked as synthetic in the data of the service, not by its name.
2. A client cannot set or remove the mark. Only the service itself does it.
3. A write with a valid QA token to this tenant works, in test and in prod.
4. A write with a QA token to any other tenant gets **403 from the gateway** and a log line. The service never sees it.
5. In prod the accounts of the QA agents are read-only: their role refuses a write, also without the gateway. A person creates them.
6. Data of the synthetic tenant is not in reports, invoices or messages to real people.

A service without a synthetic tenant is **untested** in a run of `deployed-verify.yml` with the profile `prod`, and never counts as
passed: its `api-suites` do not run, the summary names them and the service, the conclusion is `untested` and the run is red.
The other suites run as usual. A backend that names no `api-suites` is untested too, also with a tenant.

| Service | Synthetic tenant | In a run with the profile `prod` |
| --- | --- | --- |
| `website`, `crm` | Not needed: they keep no data of a tenant. A suite in `api-suites` makes them untested | Tested by their read-only suites |
| Every backend | None, and no site in `scripts/_site_probe.py` | Untested, and no suite runs |

The list is `SYNTHETIC_TENANTS` in `scripts/deployed_verify.py`, so a service cannot put itself on it. To add one, when its tenant and
the policy of the gateway exist in that environment:

1. The owner puts two secrets into the environment `deployed-verify` or `deployed-verify-prod` of the service, both limited to `main`:
   `VERIFY_SYNTHETIC_TOKEN`, a token of the class synthetic for the holder `verify`, and `VERIFY_ACCOUNT_TOKEN`, an access token of
   a normal account. The access token must live long enough; how the account signs in is open until the gateway has a login for it.
2. The caller of the service passes both in its block `secrets:`.
3. A pull request here adds the service with its environment and the path for the refusal test, and its hosts to `SITES` in
   `scripts/_site_probe.py`. Without hosts it stays untested in prod, and a run in test fails.

From then on every run for this environment, in test too, also sends the refusal test, and is red without a 403.

### The refusal test

The test proves rule 4, in test and in prod. In prod it must do no harm even when the guard is broken. So it sends only one kind of
request: **delete an id that does not exist, in a tenant that is not synthetic.**

1. Make a new random id for each run. Read it first with a normal account: the answer must be 404. Otherwise stop.
2. Send the delete without the QA token: 404 again. Another answer means that something else refuses it, and the test
   would prove nothing. Then read the id with the QA token: 404 again, because a token that is not valid gets 403 for
   everything. Only then send the delete with the QA token, and
   afterwards one more read with it, of another new id: 404.
3. **403 passes. Everything else fails**, also 404: it means that the request came through the gateway to the service.
4. Look for the log line of the refusal in the gateway.

Never use an update, a create or a delete with a filter for this test.

Steps 1 to 3 are a script, which `deployed-verify.yml` runs for a service on the list. No gateway has the policy yet, so it ran only against stand-ins. By hand:

```bash
python3 scripts/gateway_conformance.py tenant --environment test --path '/api/users/{id}' \
  --bearer-file account.token --token-file qa-synthetic.token
```

`--path` is a resource of a tenant that is **not** synthetic. Keep both files outside the repository and delete them afterwards.

## Set up

For an administrator of the organisation. Claude creates no App, key or token. Send nobody a secret value.

### Create the Apps

Do this for `vilna-hook-relay` and `vilna-qa`. `vilna-dispatch` can wait for the verify plugin (S37.4).

1. Open the settings of the organisation, **Developer settings**, **GitHub Apps**, **New GitHub App**.
2. Enter the name exactly as above, because the guards compare it. If GitHub says that it is taken, stop: the guards need another name first. Homepage: this repository. Switch **Webhook** off.
3. Set the repository permissions of the table above and nothing else. GitHub adds "Metadata: read" by itself. No organisation and no account permission.
4. Choose **Only on this account**, and create the App. Note its client ID.
5. **Install App**, **Only select repositories**: take exactly those of the table. `notification-service` only after its owning session agrees (S17.1).
6. **Generate a private key**. The browser saves a file. Store it at once (next steps), then delete the file.

For `vilna-hook-relay`:

1. Check first that the environment `hook-relay` of `qa-hooks` admits only the branch `main`.
2. `gh secret set HOOK_RELAY_APP_PRIVATE_KEY --repo VilnaCRM-Org/qa-hooks --env hook-relay < <key file>`
3. `gh variable set HOOK_RELAY_APP_CLIENT_ID --repo VilnaCRM-Org/qa-hooks --body <client ID>`

For `vilna-dispatch` the key becomes a SealedSecret ([Cluster secrets](cluster-secrets.md)). It never goes into a GitHub repository.

Afterwards write the exported permissions and the list of repositories of each App into the issue of S37.2, as evidence.

### The hook files

Three files for `.github/workflows/` of `qa-hooks`, by pull request. Copy them from
[docs/examples/qa-hooks](examples/qa-hooks), and replace `REPLACE_WITH_SHA` with a full commit of `main` of this repository.
Tests here compare their inputs and guards with the workflows that they start.

| File | Started by | What it does |
| --- | --- | --- |
| `qa-finding.yml` | `vilna-qa` | Passes the finding on as `vilna-hook-relay` |
| `qa-finding-open.yml` | `vilna-hook-relay` | Calls `qa-finding.yml` of this repository, which opens the issue. Its guard admits only `vilna-hook-relay[bot]` and the maintainers, so a direct start by `vilna-qa` ends there |
| `flag-kill.yml` | `vilna-qa` | Starts `flag-kill.yml` of this repository as `vilna-hook-relay` |

Then switch the findings on: `gh variable set QA_FINDING_ENABLED --repo VilnaCRM-Org/qa-hooks --body true`. Any other value switches them off.

### Revoke

| What | How | What still works |
| --- | --- | --- |
| Stop all findings | Set `QA_FINDING_ENABLED` to `false` in `qa-hooks` | Everything else |
| Key of `vilna-hook-relay` | App settings, **Private keys**, delete. Then remove the secret from `hook-relay` | `vilna-dispatch`, releases |
| Key of `vilna-qa` | The same. **Suspend** the installation when it must stop at once | The hooks, for maintainers |
| Key of `vilna-dispatch` | The same, then a new SealedSecret | The hooks |
| A QA token | [Shadow canary](shadow-canary.md) | The verify token and the other QA token |

An installation token that exists already works for up to one hour after its key is deleted. Suspending the installation ends it at once.

## Decisions for the owner

1. **Create the Apps?** On 2026-12-17 the decision was "no new Apps", on 2026-12-23 they moved to the later work of E37. Without
   `vilna-hook-relay` there is no finding and no kill by a QA agent.
2. **Where does the key of `vilna-hook-relay` live?** Recommended, and built: only in `qa-hooks`, as the epic says. It costs a
   third file there, because the identity that opens the issue must also start the workflow. The other way is a second copy in an environment
   `hook-relay` of this repository. Then `qa-finding.yml` of `qa-hooks` starts the one here directly. The code allows both, but the
   second one breaks the criterion "its key is in `hook-relay` of `qa-hooks` only".
3. **Who holds the key of `vilna-qa`, and how does a QA client get the QA tokens?** The epic does not say it. A client outside GitHub cannot read an
   environment secret, and `vilna-qa` may start only two workflows. Decide it together with the team-lead plugin before the tokens are created.

## Rehearsal

The runbook of S37.21. Do it in test first. A person approves the part in prod. Prod has users now, so choose a quiet hour, and write
the URL of each run and the times into the issue of S37.21.

Before: the Apps, tokens and hook files exist, and an experiment is on in test. The stub client uses only the hooks above:

```bash
uv run python tests/k3d/qa-hooks/stub_client.py finding finding.json          # prints only
uv run python tests/k3d/qa-hooks/stub_client.py --live finding finding.json   # sends
```

For `--live`, `gh` uses a token of `vilna-qa`, never your own login. `variant` also needs the QA shadow token in `QA_SHADOW_TOKEN`.

| # | Step | Passes when |
| --- | --- | --- |
| 1 | `--live finding finding.json` | One issue opens in the owning repository, with both labels |
| 2 | The same again | A comment on that issue, no second one |
| 3 | Close the issue and repeat | A new issue links the closed one |
| 4 | Send a finding without `image_digest` | The run fails, nothing opens |
| 5 | Start `qa-finding-open.yml` as `vilna-qa` | The guard fails, nothing opens |
| 6 | `--live denied promote.yml`, then `service-rollback.yml` | 403 for both. The client uses a branch that does not exist, so a mistake starts nothing |
| 7 | Start `promote.yml` with a token of `vilna-dispatch` | The guard fails, no later job starts |
| 8 | `--live variant <url> <experiment>=<variant> --expect "<text of the variant>"` | The text is there. Without the token it is not. **Waits** for OQ-VARIANT. Until then, in test: open the page in a session of `qa-agents` ([how](experiments.md#force-a-variant)) |
| 9 | `--live kill <repository> <experiment> test <reason>` | The flag serves the control variant within 2 minutes |
| 10 | Release a bad build | The canary stops before any user gets it. In prod `hold-prod` opens, `deploy/prod` goes back to the release before, the commit gets the tag `prod/failed-<commit>`, and the next promotion does not take it |
| 11 | Block GitHub with a NetworkPolicy during the analysis | The Rollout pauses and is not promoted |
| 12 | Send a header without a valid token to a canary host | 403, or the stable release. Never the canary |
| 13 | Ask the normal host twice through Cloudflare, with the shadow header | `Cache-Control: no-store`, no cache hit |
| 14 | Verify two Rollouts at the same time | Each reads only its own run |
| 15 | Leave the self-heal of Argo CD on during a canary | The routes `<name>-shadow` and `<name>-qa` stay, and the weights stay |

Steps 10 to 15 belong to [Shadow canary](shadow-canary.md) and need S37.3 and S37.4. When all pass, link the record in the P2 exit record (S0.10).
Afterwards close the issues of the rehearsal and take back the bad build.

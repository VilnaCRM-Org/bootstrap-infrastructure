# P0 flag relay: spike record (S28.5)

- Status: Proposed. The maintainers accept it (S28.5 is human-only); change this line then.
- Date: 2026-12-23
- Scope: FR-52, FR-53, FR-80; stories S28.1, S28.3, S28.4 of
  [epic E28](../issue-307-k8s-native-platform/epics.md)
- Evidence: [tests/k3d/flags](../../tests/k3d/flags/README.md), run on k3s 1.34.13

## Decision

1. The relay is GO Feature Flag 1.59.1, as the add-on `flags`, with the `github`
   retriever.
2. Services use the OpenFeature SDK of their language with the generic **OFREP** provider,
   not a provider made for GO Feature Flag. The relay can then be replaced without a
   change of the services.
3. Evaluation events leave through the log of the relay and a log shipper, **not** through
   its Kafka exporter.

## Provider for each language

| Language | Packages tried | Flag on | Unknown flag | Relay down |
| --- | --- | --- | --- | --- |
| Rust | `open-feature` 0.3.0, `open-feature-ofrep` 0.1.3 | `true`, about 1 ms | Error | Error at once |
| JavaScript, server | `@openfeature/server-sdk` 1.23.0, `@openfeature/ofrep-provider` 0.2.5 | `true`, about 4 ms | The default | The default |
| JavaScript, browser | `@openfeature/web-sdk` 1.10.0, `@openfeature/ofrep-web-provider` 0.4.3 | `true` | The default | The start fails, then the default |
| PHP | None | - | - | - |

- **Rust.** The call returns an error where JavaScript returns the default, so a service
  must write `unwrap_or(false)` or a wrapper that does.
- **Browser.** The provider throws at the start when the relay is down. The page must
  catch that. It was run in Node.js, not in a real browser, because the public host is
  closed.
- **PHP.** Not needed now: S28.2 was closed as not planned, and user-service is a Rust
  service. If core-service (PHP) needs flags, the fallback is a plain HTTP call to the
  OFREP address with the default `false` on every error. This is a question for the
  product owner only when that need is real.

The packages were run in small scratch programs against the relay, not in `crm`,
`website` or a Rust service. Their sources are at the end of this record. All three OFREP packages are below version 1.0.

## Results

| Question | Result |
| --- | --- |
| S28.1: a merged change is live within about 60 s | Yes, 17 to 30 s, with a stand-in for GitHub |
| S28.1: GitHub cannot be reached | A running relay keeps the last flags, which is better than the story asks. A relay that never read them does not start, and services use their default |
| S28.4: steps at 1, 5 and 25 % | Yes: 1.2, 5.0 and 24.8 % of 3000 users, and nobody drops out |
| S28.4: progressive ramp | Yes: 0, 26, 52, 78, 100 % |
| S28.4: exporter target down | The Kafka exporter fails this: evaluation goes on, but memory grows without a limit. Log and Vector pass it |
| S28.3: origin that is not on the list is refused | **No, not by the relay.** It allows every origin and cannot be configured. The edge has to do it |

## Outdated in the plan

| Text | Now |
| --- | --- |
| S28.2 and "the provider for PHP" in S28.5 | Not planned; user-service is Rust |
| "relay down or GitHub unreachable: code default off" (S28.1) | GitHub unreachable: the last flags stay |
| "exporter to Kafka topic" as a setting of the relay (S28.4, S37.11) | Log, then Vector, then Kafka |
| Two relays in one cluster, namespaces `flags` and `flags-test` | One cluster for each environment, one relay each in `flags`. The class `flags` of the tenancy points test services there too since the library chart 0.14.0 |
| Poll of about 60 s (FR-52) | 30 s, because ADR-39 wants a kill within 2 minutes |
| 0.10 GB for two relays | 0.18 GB requested, less in use |

The token stays a SealedSecret, as FR-52 says. The chart has its template since
2026-12-27; the owner adds the sealed value with the switch-on.

After the maintainers accept this record, the architecture needs the same corrections:
ADR-14, and the rows "Flags" and "Flag ladder and guardrails" of its table (poll,
exporter).

## Risks

- **The kill within 2 minutes (ADR-39) is not guaranteed.** It holds while the relay can
  read all files. While GitHub is down or one file is broken, a running relay keeps the
  last flags, and a merged kill waits. Turning the relay off then needs kube credentials
  and affects all services. **Accepted for now by the owner on 2026-12-27**, because the
  relay is off. Condition: before it is switched on, in test or prod, there must be a second
  way to kill a flag that also works while GitHub is down or a flag file is broken.
- All files share one set of names. Nothing in the relay stops a file from defining the
  flag of another service; `flags-lint` must refuse a foreign prefix.
- One broken flag file of any service stops the updates of all. Until `flags-lint` (S9.6)
  runs in the service repositories, nothing but the alert `FlagsStale` shows it. Flag sets
  would separate the services, but each needs its own API key.
- The relay asks callers for no key. In the cluster the NetworkPolicy stands for it. The
  public host needs its own control at the edge.

## Sources of the provider test

Start the pinned relay image with the kind `file` and one flag `website.banner` that is
on. Give each program the address of the relay, then an address where nothing listens.

Rust, with `open-feature = "0.3"`, `open-feature-ofrep = "0.1.3"` and `tokio`:

```rust
use open_feature::{EvaluationContext, OpenFeature};
use open_feature_ofrep::{OfrepOptions, OfrepProvider};
#[tokio::main]
async fn main() {
    let url = std::env::args().nth(1).unwrap();
    let p = OfrepProvider::new(OfrepOptions { base_url: url, ..Default::default() }).await.unwrap();
    let mut api = OpenFeature::singleton_mut().await; api.set_provider(p).await; let c = api.create_client();
    let ctx = EvaluationContext::default().with_targeting_key("u1");
    for k in ["website.banner", "website.banner", "nope"] {
        let t = std::time::Instant::now();
        let r = c.get_bool_value(k, Some(&ctx), None).await;
        println!("rust {k} {:?} default-off={} {:?}", r, r.clone().unwrap_or(false), t.elapsed());
    }
}
```

JavaScript, Node.js 22, with the packages of the table and `@openfeature/core`:

```js
import {OpenFeature as S} from '@openfeature/server-sdk'; import {OFREPProvider} from '@openfeature/ofrep-provider';
import {OpenFeature as W} from '@openfeature/web-sdk'; import {OFREPWebProvider} from '@openfeature/ofrep-web-provider';
const baseUrl=process.argv[2]; const t=async(n,f)=>{const a=performance.now();let v;try{v=await f()}catch(e){v='THROWS '+e.message};console.log(n,v,(performance.now()-a).toFixed(1)+'ms')};
await t('server init',async()=>{await S.setProviderAndWait(new OFREPProvider({baseUrl}));return 'ok'});
const c=S.getClient(); for(const k of ['website.banner','website.banner','nope'])await t('server '+k,()=>c.getBooleanValue(k,false,{targetingKey:'u1'}));
await W.setContext({targetingKey:'u1'});
await t('web init',async()=>{await W.setProviderAndWait(new OFREPWebProvider({baseUrl,pollInterval:0}));return 'ok'});
const w=W.getClient(); for(const k of ['website.banner','nope'])await t('web '+k,async()=>w.getBooleanValue(k,false)); await W.close(); await S.close();
```

# Proposal: judge visitor latency with little traffic (S36.6)

Issue [#688](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/issues/688). **This changes nothing.** It is a proposal for
the owner, with a simulation. All limits stay as they are.

## The problem

`visitor-latency` compares the p95 of canary and stable, as the mean of 10 minutes, and stops the canary above 1.5 times. It judges
once each version has 0.5 visitor requests a second, which is about 150 requests in the 5 minutes behind one p95. Eight of them
decide the p95. So when the pod or the node of the canary is busy once, for half a minute, those requests lift **ten** of the
twenty values of the mean, because each value looks 5 minutes back.

A release of the website failed its canary in prod on 2026-12-25, and the rule is under review since. This page does not claim
that the cause was the one described here: nobody measured it. The change of pull request 929 removes another cause, the requests
of our own watch.

## The simulation

`make simulate-canary` plays the rule with the limits of the chart, the histogram buckets of Traefik and made-up visitors: latency
around 20 ms, and now and then half a minute in which every request waits 200 ms more. 1000 canaries for each line:

| Canary | Requests per second of each version | Today stops | The proposal stops |
| --- | --- | --- | --- |
| good, nothing is ever busy | 0.6 | 0.0% ± 0.3% | 0.0% ± 0.3% |
| good, nothing is ever busy | 2 | 0.0% ± 0.3% | 0.0% ± 0.3% |
| good, both are busy 3 % of the time | 0.6 | 16.4% ± 2.3% | 0.1% ± 0.3% |
| good, both are busy 3 % of the time | 2 | 18.6% ± 2.4% | 0.0% ± 0.3% |
| good, both are busy 9 % of the time | 0.6 | 15.5% ± 2.2% | 1.7% ± 0.8% |
| good, both are busy 9 % of the time | 2 | 12.4% ± 2.0% | 0.3% ± 0.3% |
| bad, 3 times slower | 0.6 | 91.8% ± 1.7% | 91.8% ± 1.7% |
| bad, 3 times slower | 2 | 95.0% ± 1.4% | 95.0% ± 1.4% |
| bad, 6 times slower | 0.6 | 98.0% ± 0.9% | 98.0% ± 0.9% |
| bad, 6 times slower | 2 | 100.0% ± 0.3% | 100.0% ± 0.3% |
| bad, busy a quarter of the time | 0.6 | 81.2% ± 2.4% | 45.4% ± 3.1% |
| bad, busy a quarter of the time | 2 | 84.7% ± 2.2% | 37.7% ± 3.0% |
| bad, busy three quarters of the time | 0.6 | 97.7% ± 0.9% | 97.7% ± 0.9% |
| bad, busy three quarters of the time | 2 | 99.9% ± 0.3% | 99.9% ± 0.3% |

A good release is stopped in about **one of six** cases, when each version is busy 3 % of the time. Without busy moments the rule
is right. The number of visitors changes little: more visitors do not help against a busy half-minute. A test of statistical
significance was tried as well and helped hardly at all, for the same reason.

**The latencies are a model, not a measurement.** The false-alarm rate is right only as far as prod is like it. The options
`--median`, `--spread` and `--pause` take real values.

## The proposal

Keep the rule and add a second condition: stop only when **the median of the twenty values of one minute** is above the same limit
too. One busy half-minute lifts two of twenty values and no longer the median.

- No limit changes, and the canary is stopped in fewer cases, never in more.
- A canary that is slower all the time is found as before (the lines `3 times slower` and `6 times slower` are equal).
- **The price:** a canary that is slow for only a quarter of the time is stopped in about 40 % of the cases instead of 80 %.
  Afterwards only `SlowResponses` can show it, and only above a p95 of 0.25 seconds.
- It needs a recording rule for the p95 of one minute, `service:http_server_request_duration_seconds:p95_1m`, and in
  `charts/vilna-service/templates/_analysis.tpl` one more ratio with
  `quantile_over_time(0.5, service:http_server_request_duration_seconds:p95_1m{...}[10m])`. The rule passes unless both ratios
  are above the limit. It is a new version of the library chart. These queries were not run yet.

The load inside the cluster keeps its own rule, `latency-p95`, without a change.

## Decide

1. **First look at the failed AnalysisRun of 2026-12-25** and at the p95 of stable and canary in those 20 minutes, while the store
   still has them (7 days). If the canary was slow all the time, the release was slow and this proposal is not needed.
2. Is a missed "slow for a quarter of the time" acceptable for fewer false alarms? **Recommended: yes**, because a false alarm
   blocks a release for good, and the error rules are not touched.

# Epic and stories

Epic: the audit of the clusters has no open finding without a reason, and none can come back unseen.
Issue: #712 (S36.30, manifest scans).

| Story | Accepted when | Requirement |
| --- | --- | --- |
| 1. Limits and requests | GR006 finds no missing one but in the stores; the budget check is green | FR-1, FR-2, NFR-2 |
| 2. Probes | GR006 finds none missing but with a reason; the command of the two reporters is tried in the pinned image | FR-3 |
| 3. Second pods in prod | GR007 is green; the operators keep their rights | FR-4, NFR-3 |
| 4. Tokens | Five findings become one | FR-5 |
| 5. The gate | Each rule has a good and a bad example; coverage 100 percent | FR-6 to FR-8, NFR-4 |
| 6. The stores, and Argo CD in prod | One pull request for each store, one after the other. Argo CD in prod is a pull request of its own, after a day in test and after Kafka is healthy | FR-1, FR-3, FR-4, NFR-1 |

Stories 1 to 5 are the first pull request. Story 6 waits for it.

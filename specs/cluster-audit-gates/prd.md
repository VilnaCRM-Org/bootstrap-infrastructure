# Requirements

| ID | Requirement | Proof |
| --- | --- | --- |
| FR-1 | Every container of an add-on has CPU and memory requests and limits, in test and prod | GR006 |
| FR-2 | A CPU limit is at least ten times the measured use at rest and never below 500m | Table in [architecture.md](architecture.md) |
| FR-3 | Every long-running container has a readiness and a liveness probe that the pinned version documents | GR006 |
| FR-4 | What can run twice runs twice in prod, with one budget (`maxUnavailable: 1`) and a spread over the nodes | GR007 |
| FR-5 | Kubernetes mounts no token by itself where the chart allows it; who needs the API gets a token of one hour | GR006 |
| FR-6 | The guardrail job refuses a workload without FR-1 to FR-5, without root and folders of the node, and a budget that blocks a drain | Unit tests with a good and a bad example for each rule |
| FR-7 | Each exception is one entry with a reason; an entry that nothing needs fails | GR005 |
| FR-8 | One replica in test has one reason for the whole class | `docs/platform-guardrails.md` |
| NFR-1 | No store restarts by the first pull request | The rendered objects of PostgreSQL, the pooler, Kafka and Valkey do not change |
| NFR-2 | The memory plan stays as it is and stays green | `platform_budget.py check` |
| NFR-3 | No account gets a new right in the cluster. New kinds in an Argo CD project are listed for the owner | Diff of `platform/rbac`: empty |
| NFR-4 | No new workflow, no new tool, no weaker check; coverage of the scripts stays 100 percent | `make test-coverage` |

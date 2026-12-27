# An experiment from its flag file to its kill

`prove.py` runs the relay, Kafka, Vector and `ab-analysis` in containers, with the configuration that
`platform/addons/flag-events` renders. GitHub and the metrics store are a stand-in in the script: it applies the kill with the
code of `flag-kill.yml`. CI does not run it. It needs Docker, `helm` and `openssl`.

```bash
docker build -t ab-analysis:lab components/ab-analysis
```

```bash
uv run --frozen python tests/k3d/flag-events/prove.py --analysis-image ab-analysis:lab
```

It takes about two minutes. All passwords and keys are made for the run. It removes only its own containers and its
network, all named `flag-events-proof*`.

Result on 2026-12-25, relay 1.59.1, Kafka 4.3.2, Vector 0.63.0: 16 of 16 checks.

| What | Result |
| --- | --- |
| A step of 5 percent | `flags-lint` accepts it, the relay serves it to 3 to 7 percent of 2000 users |
| Counting | Every user once, forced sessions apart |
| Kafka stops | The relay answers as before, the analysis says so, and all events arrive later |
| A broken guardrail | One start of `flag-kill.yml`, then `control` for everybody. A forced session still gets the variant |
| The end | One issue with the result |
| Events deleted before they were read | An error of the run |

The image was built without `docker build`, from the same steps, because Docker Hub was not reachable.

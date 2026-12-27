#!/usr/bin/env python3
"""Runs an experiment from its flag file to its kill, with the real programs."""

from __future__ import annotations

import argparse
import contextlib
import json
import secrets
import subprocess  # nosec B404 - fixed argument lists, no shell
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

from _flag_file import read  # noqa: E402
from _flag_kill_shape import kill_text  # noqa: E402
from experiments_registry import Registry  # noqa: E402
from flags_lint import main as flags_lint  # noqa: E402
from release_record import ORG  # noqa: E402

NAME = "flag-events-proof"
KEY = "website.hero"
TOPIC = "flags.evaluations.v1"
KAFKA = "docker.io/apache/kafka:4.3.2@sha256:852a0d49fc4e656b022e7f23785411802c9a088c78a7c5e39f33969de9c227a7"  # noqa: E501
RELAY = "docker.io/gofeatureflag/go-feature-flag:v1.59.1@sha256:6491e4ff62e2f9cd6e9d26abb409c4d856ffb24c89977c34da841d42768a0f74"  # noqa: E501
# The log format of docs/flag-events.md, "What the relay needs".
LOG_FORMAT = (
    '{"event":"flag_evaluation","flag":{{ printf "%q" .Key }},'
    '"variation":{{ printf "%q" .Variation }},"userKey":{{ printf "%q" .UserKey }},'
    '"failed":{{ .Default }},"creationDate":{{ .CreationDate }},'
    '"forced":{{ eq (printf "%v" (index .Metadata "forced")) "true" }}}'
)
SERVER = """process.roles=broker,controller
node.id=1
controller.quorum.voters=1@localhost:9094
listeners=SASL_SSL://:9093,CONTROLLER://localhost:9094,ADMIN://localhost:9095
advertised.listeners=SASL_SSL://kafka.kafka.svc:9093,ADMIN://localhost:9095
listener.security.protocol.map=SASL_SSL:SASL_SSL,CONTROLLER:PLAINTEXT,ADMIN:PLAINTEXT
controller.listener.names=CONTROLLER
inter.broker.listener.name=ADMIN
sasl.enabled.mechanisms=SCRAM-SHA-512
listener.name.sasl_ssl.scram-sha-512.sasl.jaas.config=\
  org.apache.kafka.common.security.scram.ScramLoginModule required;
ssl.keystore.type=PEM
ssl.keystore.location=/proof/broker.pem
authorizer.class.name=org.apache.kafka.metadata.authorizer.StandardAuthorizer
super.users=User:ANONYMOUS
auto.create.topics.enable=false
offsets.topic.replication.factor=1
log.dirs=/tmp/kafka-data
"""
RESULTS: list[bool] = []


def check(name: str, good: bool, detail: object = "") -> None:
    """Print one result and keep it."""
    RESULTS.append(good)
    print(
        f"{'ok  ' if good else 'FAIL'} {name}{'' if good else f': {detail}'}",
        flush=True,
    )


def run(*args: str, stdin: str = "", ok: bool = True) -> str:
    """Run one command and return its output; stop on an error unless told not to."""
    done = subprocess.run(  # nosec B603
        args, input=stdin, text=True, capture_output=True, check=False
    )
    if ok and done.returncode:
        raise SystemExit(f"{' '.join(args[:4])}: {(done.stdout + done.stderr)[-900:]}")
    return done.stdout + done.stderr


def docker(*args: str, ok: bool = True) -> str:
    """Run one docker command."""
    return run("docker", *args, ok=ok)


def until(test: Callable[[], bool], seconds: int = 60) -> bool:
    """Wait until the test holds."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        with contextlib.suppress(OSError):
            if test():
                return True
        time.sleep(1)
    return False


class Outside(BaseHTTPRequestHandler):
    """GitHub and the metrics store. A dispatch of flag-kill.yml edits the flag file."""

    broken = False
    calls: list[tuple[str, Any]] = []
    flags: Path

    def do_GET(self) -> None:  # noqa: N802
        """Answer a guardrail query, or say that there is no issue yet."""
        sample = [{"metric": {}, "value": [1, "1"]}] if Outside.broken else []
        answer = {
            "status": "success",
            "data": {"resultType": "vector", "result": sample},
        }
        self._send(200, answer if "/query" in self.path else [])

    def do_POST(self) -> None:  # noqa: N802
        """Take the numbers, a token request, an issue or a dispatch."""
        body = self.rfile.read(int(self.headers["content-length"])).decode()
        Outside.calls.append((self.path, body))
        if self.path.endswith("/dispatches"):
            inputs = json.loads(body)["inputs"]
            file = read(Outside.flags.read_text())
            Outside.flags.write_text(
                kill_text(file, inputs["experiment"], inputs["environment"])
            )
        self._send(201 if "import" not in self.path else 204, {"token": "ghs_made-up"})

    def _send(self, code: int, answer: Any) -> None:
        body = b"" if code == 204 else json.dumps(answer).encode()
        self.send_response(code)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: Any) -> None:
        """Say nothing."""


def flag_file(today: datetime) -> str:
    """Return an experiment that began yesterday; its second step serves 5 percent."""
    start = f"{today - timedelta(days=1):%Y-%m-%d}"
    experiment = {
        "owner": "@VilnaCRM-Org/website-owners",
        "hypothesis": "A blue hero brings more sign-ups.",
        "metrics": {"primary": "signup_rate"},
        "guardrails": [{"name": "errors", "query": "vector(1) > 1"}],
        "killCondition": "The guardrail is broken.",
        "control": "control",
        "startDate": start,
        "maximumDurationDays": 14,
        "minimumSampleSize": 3,
        "qaRules": ["qa-blue"],
    }
    steps = [
        {
            "date": f"{start}T0{hour}:00:00Z",
            "defaultRule": {"percentage": {"control": 100 - share, "blue": share}},
        }
        for hour, share in enumerate((1, 5))
    ]
    flag = {
        "codeDefault": "plain",
        "variations": {"control": "plain", "blue": "blue"},
        "experiment": experiment,
        "targeting": [
            {
                "name": "qa-blue",
                "query": f'qa-agents eq "{KEY}=blue"',
                "variation": "blue",
            },
            {
                "name": "qa",
                "query": "qa eq true",
                "percentage": {"control": 50, "blue": 50},
            },
        ],
        "defaultRule": {"variation": "control"},
        "scheduledRollout": steps,
    }
    text = yaml.safe_dump({KEY: flag}, sort_keys=False)
    for step in steps:
        text = text.replace(f"'{step['date']}'", str(step["date"]))
    return text


class Proof:
    """The programs of one run, in containers on a network of their own."""

    def __init__(self, folder: Path, args: argparse.Namespace) -> None:
        self.folder, self.args = folder, args
        self.today = datetime.now(UTC)
        for name in ("flags", "log", "login", "github", "kafka", "state", "ca"):
            (folder / name).mkdir()
            (folder / name).chmod(0o777)
        Outside.flags = folder / "flags" / "test.yaml"

    def container(
        self, name: str, image: str, *options: str, command: Any = ()
    ) -> None:
        """Start one container in the background."""
        docker(
            "run", "--detach", "--name", f"{NAME}-{name}", "--network", NAME,
            *options, image, *command,
        )  # fmt: skip

    def ready(self, name: str, test: Callable[[], bool]) -> None:
        """Wait for one program; stop with its log when it does not start."""
        if not until(test):
            raise SystemExit(docker("logs", "--tail", "20", f"{NAME}-{name}"))

    def certificates(self) -> None:
        """Make an authority and the certificate of the broker, for this run only."""
        where = self.folder
        new = ("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2")
        ca, key = where / "ca" / "ca.crt", where / "ca.key"
        run(*new, "-subj", "/CN=proof", "-keyout", str(key), "-out", str(ca))
        leaf, leaf_key = where / "leaf.crt", where / "leaf.key"
        run(
            *new, "-subj", "/CN=kafka", "-CA", str(ca), "-CAkey", str(key),
            "-addext", "subjectAltName=DNS:kafka.kafka.svc",
            "-addext", "basicConstraints=critical,CA:FALSE",
            "-keyout", str(leaf_key), "-out", str(leaf),
        )  # fmt: skip
        pem = where / "broker.pem"
        pem.write_text(leaf_key.read_text() + leaf.read_text() + ca.read_text())
        pem.chmod(0o644)
        (where / "kafka" / "ca.crt").write_text(ca.read_text())
        # Random, for this run only, in a folder that nobody else can open. The programs
        # read them from there, and this script never holds them.
        for name in ("kafka", "login"):
            target = where / name / "password"
            # Vector would take a line break at the end as a part of the password.
            make = 'openssl rand -hex 24 | tr -d "\\n" > "$0"'
            run("bash", "-c", make, str(target))
            target.chmod(0o644)
        app = where / "github"
        run(
            "openssl",
            "genrsa",
            "-traditional",
            "-out",
            str(app / "private-key"),
            "2048",
        )
        (app / "private-key").chmod(0o644)
        (app / "app-id").write_text("1")
        (app / "installation-id").write_text("2")

    def kafka(self) -> None:
        """Start Kafka as on the platform: TLS, SCRAM and one right for each user."""
        (self.folder / "server.properties").write_text(SERVER)
        users = " ".join(
            f'--add-scram "SCRAM-SHA-512=[name=flags-{user},'
            f'password=$(cat /proof/{name}/password)]"'
            for user, name in (("analysis", "kafka"), ("shipper", "login"))
        )
        start = self.folder / "start.sh"
        start.write_text(
            "cd /opt/kafka/bin; [ -d /tmp/kafka-data ] || ./kafka-storage.sh format -t "
            f"$(./kafka-storage.sh random-uuid) -c /proof/server.properties {users}\n"
            "exec ./kafka-server-start.sh /proof/server.properties\n"
        )
        proof = [
            f"{self.folder / n}:/proof/{n}:ro"
            for n in ("broker.pem", "server.properties", "start.sh", "kafka", "login")
        ]  # noqa: E501
        volumes = [part for volume in proof for part in ("--volume", volume)]
        self.container(
            "kafka", self.args.kafka_image, "--network-alias", "kafka.kafka.svc",
            "--entrypoint", "bash", *volumes, command=("/proof/start.sh",),
        )  # fmt: skip
        self.ready(
            "kafka", lambda: "rror" not in self.admin("topics", "--list", ok=False)
        )
        self.admin("topics", "--create", "--topic", TOPIC, "--partitions", "3")
        for user, right in (("shipper", "Write"), ("analysis", "Read")):
            self.admin(
                "acls", "--add", "--allow-principal", f"User:flags-{user}", "--topic",
                TOPIC, "--operation", right, "--operation", "Describe",
            )  # fmt: skip

    def admin(self, tool: str, *args: str, ok: bool = True) -> str:
        """Run one tool of Kafka in the broker, where no login is needed."""
        script = f"/opt/kafka/bin/kafka-{tool}.sh"
        base = ("exec", f"{NAME}-kafka", script, "--bootstrap-server", "localhost:9095")
        return docker(*base, *args, ok=ok)

    def relay(self) -> None:
        """Start the relay, and write its log like the node writes the log of a pod."""
        config = {
            "server": {"mode": "http", "port": 1031, "monitoringPort": 1032},
            "logFormat": "json",
            "pollingInterval": 1000,
            "retrievers": [{"kind": "file", "path": "/flags/test.yaml"}],
            "exporters": [
                {"kind": "log", "flushInterval": 500, "logFormat": LOG_FORMAT}
            ],
        }
        (self.folder / "relay.yaml").write_text(yaml.safe_dump(config, width=10**6))
        self.container(
            "relay", self.args.relay_image, "--publish", "127.0.0.1::1031",
            "--volume", f"{self.folder / 'relay.yaml'}:/relay.yaml:ro",
            "--volume", f"{self.folder / 'flags'}:/flags:ro",
            command=("/go-feature-flag", "--config=/relay.yaml"),
        )  # fmt: skip
        self.address = "http://" + docker("port", f"{NAME}-relay", "1031").split()[0]
        pod = self.folder / "log" / "flags_flags-0_uid" / "relay"
        pod.mkdir(parents=True)
        Thread(target=self._copy_log, args=(pod / "0.log",), daemon=True).start()
        self.ready("relay", lambda: self.ask("0" * 64) != "")

    def _copy_log(self, target: Path) -> None:
        with subprocess.Popen(  # nosec B603 B607
            ["docker", "logs", "--follow", f"{NAME}-relay"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        ) as process, target.open("a") as out:  # fmt: skip
            for line in process.stdout or ():
                out.write(
                    f"{datetime.now(UTC):%Y-%m-%dT%H:%M:%S.%f}000Z stdout F {line}"
                )
                out.flush()

    def ask(self, user: str, **context: Any) -> str:
        """Return the variant of one user, asked the way an SDK asks (OFREP)."""
        body = json.dumps({"context": {"targetingKey": user, **context}}).encode()
        request = urllib.request.Request(  # noqa: S310 - the relay on 127.0.0.1
            f"{self.address}/ofrep/v1/evaluate/flags/{KEY}",
            body,
            {"content-type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5) as answer:  # noqa: S310  # nosec B310
            return str(json.load(answer)["variant"])

    def shipper(self) -> None:
        """Start Vector with exactly the configuration that the chart renders."""
        chart = ROOT / "platform" / "addons" / "flag-events"
        values = {
            "enabled": True,
            "kafka": {
                "namespace": "kafka",
                "authority": (self.folder / "ca" / "ca.crt").read_text(),
            },
            "shipper": {"encryptedPassword": "made-up"},
        }
        rendered = run(
            self.args.helm, "template", "flag-events", str(chart), "-n", "flag-events",
            "-f", str(chart / "values-test.yaml"), "-f", "-", stdin=json.dumps(values),
        )  # fmt: skip
        documents = [d for d in yaml.safe_load_all(rendered) if d]
        config = next(
            d["data"]["ship.yaml"]
            for d in documents
            if "ship.yaml" in d.get("data", {})
        )
        pod = next(d for d in documents if d["kind"] == "DaemonSet")["spec"]["template"]
        image = pod["spec"]["containers"][0]["image"]
        limit = pod["spec"]["containers"][0]["resources"]["limits"]["memory"]
        limit = limit.replace("Mi", "m")
        (self.folder / "ship.yaml").write_text(config)
        mounts = {"ship.yaml": "/etc/vector/ship.yaml", "log": "/var/log/pods",
                  "ca": "/etc/kafka-ca", "login": "/etc/kafka-login"}  # fmt: skip
        volumes = [
            p for n, t in mounts.items() for p in ("-v", f"{self.folder / n}:{t}:ro")
        ]
        self.container(
            "vector", self.args.vector_image or image, "--read-only",
            "--cap-drop", "ALL",
            "--memory", limit, "--user", "0:0", "--tmpfs", "/vector-data-dir", *volumes,
            command=("--config", "/etc/vector/ship.yaml"),
        )  # fmt: skip

    def analyse(self) -> dict[str, Any]:
        """Run the analysis once and return its report."""
        gateway = f"http://{self.gateway}:{self.port}"
        docker(
            "run", "--rm", "--name", f"{NAME}-analysis", "--network", NAME,
            "--read-only",
            "--cap-drop", "ALL", "-v", f"{self.folder / 'state'}:/state",
            "-v", f"{self.folder / 'kafka'}:/etc/kafka:ro",
            "-v", f"{self.folder / 'github'}:/etc/github:ro", self.args.analysis_image,
            "--environment", "test", "--experiments", "/state/experiments.json",
            "--kafka-credentials", "/etc/kafka",
            "--events", f"kafka://flags-analysis@kafka.kafka.svc:9093/{TOPIC}",
            "--state", "/state/state.json", "--report", "/state/report.json",
            "--metrics-url", gateway, "--api-url", gateway,
            "--credentials", "/etc/github",
            ok=False,
        )  # fmt: skip
        return dict(json.loads((self.folder / "state" / "report.json").read_text()))

    def registry(self, *, empty: bool = False) -> None:
        """Write the list of experiments, as experiments-registry.yml does."""
        flag = read(Outside.flags.read_text()).flags[KEY]
        entry = Registry(None, self.today)._entry(f"{ORG}/website", "test", KEY, flag)
        listed = [] if empty else [entry]
        document = {
            "schemaVersion": 1,
            "generatedAt": f"{self.today:%Y-%m-%dT%H:%M:%SZ}",
            "experiments": listed,
        }
        (self.folder / "state" / "experiments.json").write_text(json.dumps(document))

    def steps(self) -> None:
        """Every check, in the order of the life of an experiment."""
        text = flag_file(self.today)
        Outside.flags.write_text(text)
        service = ["--service", "website", "--environment", "test"]
        bad = flags_lint(["files", str(Outside.flags), *service])
        check("flags-lint accepts the flag file with a step of 5 percent", not bad)
        self.relay()
        users = [secrets.token_hex(32) for _ in range(2000)]
        blue = sum(self.ask(user) == "blue" for user in users) / 20
        check("the relay serves the step of 5 percent", 3 < blue < 7, f"{blue} percent")
        qa = {"qa-agents": f"{KEY}=blue"}
        mark = {"gofeatureflag": {"exporterMetadata": {"forced": True}}}
        forced = {self.ask(user, **qa, **mark) for user in users[:50]}
        check("the field qa-agents forces the variant", forced == {"blue"}, forced)
        self.kafka()
        self.shipper()
        self.registry()
        report: dict[str, Any] = {}

        def counted(number: int) -> Callable[[], bool]:
            def test() -> bool:
                report.update(self.analyse())
                return bool(report["experiments"][0]["variants"][0]["users"] >= number)

            return test

        until(counted(1500), 120)
        found = report["experiments"][0]
        seen = {v["name"]: v["users"] for v in found["variants"]}
        exact = sum(seen.values()) == 2001 and seen["blue"] == round(blue * 20)
        check("every user counts once, from the log through Kafka", exact, seen)
        check("forced evaluations are counted apart", found["forced"] == 50, found)
        check(
            "without a broken guardrail nothing is ended",
            found["outcome"] == "running",
            found,
        )
        self.outage(users[:300], counted)
        self.end(users, report)

    def outage(self, again: list[str], counted: Any) -> None:
        """Kafka is away: the flags go on, and nothing is lost."""
        docker("stop", f"{NAME}-kafka")
        fresh = [secrets.token_hex(32) for _ in range(300)]
        started = time.monotonic()
        for user in again + fresh:
            self.ask(user)
        took = time.monotonic() - started
        check("without Kafka the relay answers as before", took < 30, f"{took:.1f} s")
        errors = self.analyse()["errors"]
        check(
            "without Kafka the analysis runs and says so",
            any("Kafka" in e for e in errors),
            errors,
        )
        docker("start", f"{NAME}-kafka")
        check("the evaluations of the outage arrive, repeated users count once",
              until(counted(1500 + 200), 120)
              and until(lambda: self.total() == 2301, 60), self.total())  # fmt: skip

    def total(self) -> int:
        """Return the number of users of all variants after one more run."""
        return sum(v["users"] for v in self.analyse()["experiments"][0]["variants"])

    def end(self, users: list[str], report: dict[str, Any]) -> None:
        """A broken guardrail ends the experiment, and its result goes to GitHub."""
        Outside.broken = True
        report = self.analyse()
        found = report["experiments"][0]
        check(
            "a broken guardrail asks for the kill",
            found["outcome"] == "killRequested",
            report,
        )
        sent = [
            json.loads(b)
            for p, b in Outside.calls
            if p.endswith("flag-kill.yml/dispatches")
        ]
        inputs = {"repository": "website", "experiment": KEY, "environment": "test"}
        first = sent[0]["inputs"]
        once = len(sent) == 1 and sent[0]["ref"] == "main"
        once = once and len(first) == 4 and inputs.items() <= first.items()
        check("flag-kill.yml gets its four inputs once", once, sent)
        gone = until(
            lambda: {self.ask(user) for user in users[:200]} == {"control"}, 30
        )
        check("after the kill everybody gets control", gone)
        check(
            "a forced session still sees the variant",
            self.ask(users[0], **{"qa-agents": f"{KEY}=blue"}) == "blue",
        )
        self.registry(empty=True)
        self.analyse()
        self.analyse()
        issues = [
            json.loads(b) for p, b in Outside.calls if p.endswith("/website/issues")
        ]
        check(
            "the result is one issue",
            len(issues) == 1 and "guard" in issues[0]["body"],
            issues,
        )
        numbers = [b for p, b in Outside.calls if p.endswith("/import/prometheus")]
        check(
            "every run sends its numbers",
            "ab_analysis_errors 0" in numbers[-1],
            numbers[-1:],
        )
        self.lost(users)

    def lost(self, users: list[str]) -> None:
        """Events that Kafka deleted before they were read are reported."""
        for user in users[:100]:
            self.ask(user)
        time.sleep(8)
        partitions = [{"topic": TOPIC, "partition": n, "offset": -1} for n in range(3)]
        wish = json.dumps({"partitions": partitions, "version": 1})
        docker("exec", f"{NAME}-kafka", "bash", "-c", f"echo '{wish}' > /tmp/wish.json")
        self.admin("delete-records", "--offset-json-file", "/tmp/wish.json")
        errors = self.analyse()["errors"]
        check(
            "events that were deleted unread are an error",
            any("deleted" in e for e in errors),
            errors,
        )

    def start(self) -> None:
        """Make the network and the stub, then run the steps."""
        docker("network", "create", NAME)
        form = "{{ (index .IPAM.Config 0).Gateway }}"
        self.gateway = docker("network", "inspect", "--format", form, NAME).strip()
        server = ThreadingHTTPServer((self.gateway, 0), Outside)
        self.port = server.server_address[1]
        Thread(target=server.serve_forever, daemon=True).start()
        self.certificates()
        self.steps()


@contextlib.contextmanager
def cleaned() -> Iterator[None]:
    """Remove what a run leaves, and only that."""
    names = [f"{NAME}-{part}" for part in ("kafka", "relay", "vector", "analysis")]
    try:
        yield
    finally:
        docker("rm", "--force", "--volumes", *names, ok=False)
        docker("network", "rm", NAME, ok=False)


def main() -> int:
    """Return 1 when a check fails."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--analysis-image", required=True)
    parser.add_argument("--helm", default="helm")
    parser.add_argument("--kafka-image", default=KAFKA)
    parser.add_argument("--relay-image", default=RELAY)
    parser.add_argument("--vector-image", help="default: the image of the chart")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder, cleaned():
        Path(folder).chmod(0o755)
        proof = Proof(Path(folder), args)
        proof.start()
    print(f"{sum(RESULTS)} of {len(RESULTS)} checks passed")
    return int(not all(RESULTS))


if __name__ == "__main__":
    raise SystemExit(main())

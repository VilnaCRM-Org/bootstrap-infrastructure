"""Prove the firewall of the edge with the real Traefik and the values of the chart.

It renders the add-on ``edge`` with tests/values/waf.yaml and starts Traefik and the
firewall with the images, arguments, variables and limits of that render. Only the way
to a backend is its own. Then it sends the requests of
components/edge-waf/internal/waf/testdata/requests.json through the edge and checks:

- detection: every request passes, each attack is in the log, no normal request is;
- the log holds nothing of a request but the host, the method and the Ray ID;
- a stopped, a hanging and a flooded firewall lets requests pass and stays in its limit;
- blocking: attacks get 403 and normal requests still pass.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import http.client
import json
import socket
import subprocess  # nosec B404 - docker and helm with fixed arguments
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[3]
CHART = ROOT / "platform/addons/edge"
SAMPLES = ROOT / "components/edge-waf/internal/waf/testdata/requests.json"
NAME = "edge-waf-proof"
WAF_HOST = "edge-waf.edge.svc.cluster.local"
HOST = "app.vilnacrm.com"
RAY = "0123456789abcdef-FRA"
ADDRESS = "203.0.113.7"
ATTACK = "/private-path?id=1%27%20OR%20%271%27%3D%271"
BODY_LIMIT = 65536
# Of the memory limit, under a flood of the largest bodies.
PEAK_SHARE = 0.95
CLIENTS = 1600
# Traefik counts what is in flight for each router alone, so a flood uses many hosts.
ROUTERS = 16
HOSTS = [HOST, *(f"h{number}.example.test" for number in range(1, ROUTERS))]
MARK = "canary-of-the-proof"


class ProofError(Exception):
    """A step did not show what it must show."""


def need(holds: bool, message: str) -> None:
    """Stop the proof unless ``holds``."""
    if not holds:
        raise ProofError(message)
    print(f"ok: {message}", flush=True)


def docker(*argv: str) -> str:
    """Run one docker command and return what it prints."""
    done = subprocess.run(  # nosec B603 B607
        ["docker", *argv], check=False, capture_output=True, text=True
    )
    if done.returncode:
        raise ProofError(f"docker {argv[0]}: {done.stderr.strip()}")
    return done.stdout.strip()


def render(helm: str) -> dict[tuple[str, str], Any]:
    """The objects of the add-on in prod with the firewall on."""
    argv = [helm, "template", "edge", str(CHART), "--namespace", "edge"]
    for name in ("values-prod.yaml", "tests/values/waf.yaml"):
        argv += ["--values", str(CHART / name)]
    text = subprocess.run(argv, check=True, capture_output=True, text=True).stdout  # nosec B603
    docs = filter(None, yaml.safe_load_all(text))
    return {(doc["kind"], doc["metadata"]["name"]): doc for doc in docs}


def container(docs: dict[tuple[str, str], Any], name: str) -> dict[str, Any]:
    """The only container of a Deployment."""
    (found,) = docs["Deployment", name]["spec"]["template"]["spec"]["containers"]
    return found


def size(quantity: str) -> int:
    """A quantity in Mi, the only unit of the two limits, in bytes."""
    return int(quantity.removesuffix("Mi")) * 2**20


def limits(part: dict[str, Any]) -> list[str]:
    """The limits and the locks that both containers have in the cluster."""
    memory = str(size(part["resources"]["limits"]["memory"]))
    return [
        *("--memory", memory, "--memory-swap", memory),
        *("--read-only", "--cap-drop", "ALL", "--user", "65532:65532"),
    ]


def start_waf(part: dict[str, Any], image: str, mode: str) -> None:
    """Start the firewall, in place of the one before."""
    with contextlib.suppress(ProofError):
        docker("rm", "--force", f"{NAME}-waf")
    variables = [f"--env={item['name']}={item['value']}" for item in part["env"]]
    arguments = [
        item.replace("--mode=detect", f"--mode={mode}") for item in part["args"]
    ]
    docker(
        *("run", "--detach", "--name", f"{NAME}-waf", "--network", NAME),
        *("--network-alias", WAF_HOST, *limits(part), *variables, image, *arguments),
    )


def start_edge(docs: dict[tuple[str, str], Any], folder: Path) -> str:
    """Start Traefik and return its port. Its own /ping stands for the backend."""
    part = container(docs, "traefik")
    (text,) = docs["ConfigMap", "traefik-file-provider"]["data"].values()
    config = yaml.safe_load(text)
    for number, host in enumerate(HOSTS):
        config["http"]["routers"][f"backend-{number}"] = {
            "entryPoints": ["web"],
            "rule": f"Host(`{host}`)",
            "service": "ping@internal",
        }
    # The ping refuses while Traefik stops, so this one goes to another program.
    config["http"]["routers"]["real"] = {
        "entryPoints": ["web"],
        "rule": f"Host(`{HOST}`) && Path(`/healthz`)",
        "service": "edge-waf",
    }
    file = folder / "edge.yaml"
    file.write_text(yaml.safe_dump(config), encoding="utf-8")
    file.chmod(0o644)
    plain = [item for item in part["env"] if "value" in item]
    variables = [f"--env={item['name']}={item['value']}" for item in plain]
    # Without the Gateways of the cluster, and with the one file instead of its folder.
    arguments = [
        item
        for item in part["args"]
        if not item.lower().startswith(("--providers.", "--metrics."))
    ]
    docker(
        *("run", "--detach", "--name", f"{NAME}-edge", "--network", NAME),
        *(*limits(part), "--publish", "127.0.0.1::8000"),
        *("--volume", f"{file}:/edge.yaml:ro", *variables, part["image"], *arguments),
        "--providers.file.filename=/edge.yaml",
    )
    return docker("port", f"{NAME}-edge", "8000/tcp").splitlines()[0].rpartition(":")[2]


def send(
    port: str,
    method: str,
    uri: str,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
) -> int:
    """The status that a visitor gets."""
    link = http.client.HTTPConnection("127.0.0.1", int(port), timeout=30)
    usual = {
        "Host": HOST,
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140.0",
        "Accept": "*/*",
        "CF-Ray": RAY,
        "CF-Connecting-IP": ADDRESS,
    }
    if body:
        usual["Content-Type"] = "application/json"
    link.request(method, uri, body or None, {**usual, **(headers or {})})
    status = link.getresponse().status
    link.close()
    return status


def send_sample(port: str, sample: dict[str, Any]) -> int:
    """Send one request of requests.json."""
    body = sample.get("body", "")
    if "json" in sample:
        body = json.dumps(sample["json"], ensure_ascii=False)
    return send(
        port, sample["method"], sample["uri"], body.encode(), sample.get("headers")
    )


def wait(port: str) -> None:
    """Until the edge answers and the firewall is asked."""
    for _ in range(100):
        with contextlib.suppress(OSError, http.client.HTTPException):
            before = len(log())
            if send(port, "GET", ATTACK) and len(log()) > before:
                return
        time.sleep(0.2)
    raise ProofError("the edge does not reach the firewall")


def log() -> list[dict[str, Any]]:
    """The lines of the firewall about single requests."""
    lines = [json.loads(line) for line in docker("logs", f"{NAME}-waf").splitlines()]
    return [line for line in lines if line["event"] == "waf_finding"]


def peak(name: str) -> float:
    """The most memory that a container has held, as a share of its limit."""
    ident = docker("inspect", "--format", "{{.Id}}", f"{NAME}-{name}")
    limit = int(docker("inspect", "--format", "{{.HostConfig.Memory}}", ident))
    for path in (
        f"docker/{ident}/memory.peak",
        f"system.slice/docker-{ident}.scope/memory.peak",
        f"memory/docker/{ident}/memory.max_usage_in_bytes",
    ):
        file = Path("/sys/fs/cgroup") / path
        if file.exists():
            return int(file.read_text(encoding="ascii")) / limit
    raise ProofError("this machine does not show the peak of the memory")


def prove_detection(port: str, samples: dict[str, Any]) -> None:
    """Everything passes, and the log names the attacks and nothing else."""
    before = len(log())
    codes = [send_sample(port, sample) for sample in samples["normal"]]
    need(set(codes) == {200}, f"detect: {len(codes)} normal requests pass")
    need(len(log()) == before, "detect: none of them is in the log")
    for sample in samples["attacks"]:
        code, line = send_sample(port, sample), log()[-1]
        found = {match["attack"] for match in line["matches"]}
        before += 1
        shown = len(log()) == before and sample["attack"] in found
        need(
            code == 200 and shown and line["would_block"] and not line["blocked"],
            f"detect: {sample['name']} passes and is reported as {sample['attack']}",
        )


def prove_privacy(port: str) -> None:
    """Nothing of a request gets into any log."""
    payload = json.dumps({"query": f"' OR '1'='1 {MARK}", MARK: f"{MARK} ' OR 1=1--"})
    headers = {
        "Authorization": f"Bearer {MARK}",
        "Cookie": f"{MARK}={MARK}",
        "Referer": f"https://x.test/{MARK}",
    }
    send(port, "POST", f"/{MARK}?{MARK}={MARK}", payload.encode(), headers)
    line = log()[-1]
    want = {"host": HOST, "method": "POST", "trace_id": RAY, "would_block": True}
    need(want.items() <= line.items(), "the line has host, method and the Ray ID")
    texts = [
        subprocess.run(  # nosec B603 B607
            ["docker", "logs", f"{NAME}-{name}"],
            check=True,
            capture_output=True,
            text=True,
        )
        for name in ("waf", "edge")
    ]
    whole = "".join(done.stdout + done.stderr for done in texts)
    hidden = (MARK, ADDRESS, "private-path", "' OR")
    need(not any(item in whole for item in hidden), "no log has more of a request")


def prove_failures(port: str) -> None:
    """A firewall that cannot answer does not stop a visitor."""
    forged = {"X-Forwarded-Uri": "/", "X-Forwarded-Method": "GET"}
    before = len(log())
    send(port, "GET", ATTACK, headers=forged)
    need(len(log()) == before + 1, "a forged X-Forwarded-Uri hides nothing")
    need(send(port, "POST", "/", b"a" * BODY_LIMIT) == 200, "the longest body passes")
    code = send(port, "POST", "/", b"a" * (BODY_LIMIT + 1))
    need(code == 401, "a longer body gets 401 from Traefik, as docs/edge-waf.md says")
    docker("pause", f"{NAME}-waf")
    start = time.monotonic()
    code, took = send(port, "GET", "/"), time.monotonic() - start
    docker("unpause", f"{NAME}-waf")
    need(code == 200 and took < 2, f"hanging: a request passes after {took:.1f} s")
    docker("stop", f"{NAME}-waf")
    start = time.monotonic()
    code, took = send(port, "GET", "/"), time.monotonic() - start
    need(code == 200 and took < 2, f"stopped: a request passes after {took:.1f} s")
    docker("start", f"{NAME}-waf")
    wait(port)


def visitor(number: int) -> dict[str, str]:
    """An address of its own for each visitor, and one of the hosts."""
    address = f"2001:db8::{number:x}"
    return {"Host": HOSTS[number % ROUTERS], "CF-Connecting-IP": address}


def flood(port: str, method: str, body: bytes, headers: dict[str, str]) -> set[int]:
    """The answers to many requests from many addresses."""
    with concurrent.futures.ThreadPoolExecutor(CLIENTS) as pool:
        asked = [
            pool.submit(
                send, port, method, "/api/graphql", body, {**headers, **visitor(number)}
            )
            for number in range(3 * CLIENTS)
        ]
    return {item.result() for item in asked}


def prove_stalled(port: str, alone: bool) -> None:
    """Keep many uploads open, each one byte short, from one address or from many."""
    with contextlib.ExitStack() as links:
        for number in range(CLIENTS):
            upload = socket.create_connection(("127.0.0.1", int(port)))
            link = links.enter_context(upload)
            head = [
                "POST / HTTP/1.1",
                f"Content-Length: {BODY_LIMIT}",
                *(f"{k}: {v}" for k, v in visitor(0 if alone else number).items()),
            ]
            with contextlib.suppress(OSError):
                link.sendall("\r\n".join([*head, "", "a" * (BODY_LIMIT - 1)]).encode())
        time.sleep(2)
        got = send(port, "GET", "/", headers=visitor(0)), send(port, "GET", "/")
    want, who = ((429, 200), "one address") if alone else ((429, 429), "many addresses")
    need(got == want, f"{CLIENTS} stalled uploads of {who}: another one gets {want[1]}")
    time.sleep(1)
    need(send(port, "GET", "/") == 200, "after them a visitor gets in")


def prove_flood(port: str) -> None:
    """More than fits at once: nobody is killed, and visitors get in afterwards."""
    text = "field_abc { id name } " * (BODY_LIMIT // 22 - 10)
    body = json.dumps({"query": text}).encode()
    cookie = {"Cookie": "a=" + "'(<x;" * 3200}
    for name, method, load, headers in (
        ("large bodies", "POST", body, {}),
        ("cookies that are slow to inspect", "GET", b"", cookie),
    ):
        codes = flood(port, method, load, headers)
        need(codes <= {200, 429}, f"flood of {name}: only 200 and 429")
    prove_stalled(port, alone=True)
    prove_stalled(port, alone=False)
    for name in ("waf", "edge"):
        killed = docker("inspect", "--format", "{{.State.OOMKilled}}", f"{NAME}-{name}")
        held = peak(name)
        need(
            killed == "false" and held < PEAK_SHARE,
            f"floods: {name} held {held:.0%} of its memory limit",
        )


def prove_blocking(port: str, samples: dict[str, Any]) -> None:
    """The same rules with the switch on."""
    codes = {send_sample(port, sample) for sample in samples["attacks"]}
    need(codes == {403}, "block: every attack gets 403")
    codes = {send_sample(port, sample) for sample in samples["normal"]}
    need(codes == {200}, "block: every normal request passes")
    docker("stop", f"{NAME}-waf")
    need(send(port, "GET", ATTACK) == 200, "block: a stopped firewall blocks nothing")


def prove_stop(port: str) -> None:
    """While Traefik stops, it still answers the requests that arrive."""
    codes = [send(port, "GET", "/healthz")]
    docker("kill", "--signal", "TERM", f"{NAME}-edge")
    end = time.monotonic() + 4
    while time.monotonic() < end:
        codes.append(send(port, "GET", "/healthz"))
    need(set(codes) == {200}, f"stop of Traefik: {len(codes)} requests in 4 s get 200")


def clean() -> None:
    """Remove what this script started."""
    for argv in (
        ("rm", "--force", f"{NAME}-waf"),
        ("rm", "--force", f"{NAME}-edge"),
        ("network", "rm", NAME),
    ):
        with contextlib.suppress(ProofError):
            docker(*argv)


def main() -> int:
    """Run the proof and clean up."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="image of components/edge-waf")
    parser.add_argument("--helm", default="helm")
    options = parser.parse_args()
    samples = json.loads(SAMPLES.read_text(encoding="utf-8"))
    docs = render(options.helm)
    waf = container(docs, "edge-waf")
    clean()
    try:
        with tempfile.TemporaryDirectory(prefix=f"{NAME}-") as name:
            folder = Path(name)
            folder.chmod(0o755)
            docker("network", "create", NAME)
            start_waf(waf, options.image, "detect")
            port = start_edge(docs, folder)
            wait(port)
            prove_detection(port, samples)
            prove_privacy(port)
            prove_failures(port)
            prove_flood(port)
            start_waf(waf, options.image, "block")
            wait(port)
            prove_blocking(port, samples)
            docker("start", f"{NAME}-waf")
            wait(port)
            prove_stop(port)
    except ProofError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    finally:
        clean()
    return 0


if __name__ == "__main__":
    sys.exit(main())

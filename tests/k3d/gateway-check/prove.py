#!/usr/bin/env python3
"""Run the gateway check against the released images of both services. See README.md.

It starts both services with Docker Compose, registers the reviewed routes and runs the
script of the chart: once as it must pass, and once for each protection that is taken
away, where exactly the named step must fail.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess  # nosec B404
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LIBRARY = ROOT / "charts/vilna-service"
NETWORK = "gateway-check"
CONTROL_PORT = "18081"
ADMIN = "00000000-0000-4000-8000-000000000001"
ORIGIN = "https://app.vilnacrmtest.com"
FOREIGN = "https://foreign.example"
SERVICE = "user-service"
# The gateway asks no role for these; user-service checks token, session and owner.
WITHOUT_ROLE = {
    ("POST", "/api/signout"),
    ("POST", "/api/users/{id}/avatar"),
    ("DELETE", "/api/users/{id}/avatar"),
}
# The case, and how user-service starts in it.
SETTINGS = {
    "no-limit": {"SIGNIN_IP_RATE_LIMIT_MAX_REQUESTS": "1000"},
    # It believes nobody, so every client has the address of the gateway.
    "lost-address": {"GATEWAY_TRUSTED_CIDRS": "203.0.113.0/24"},
}
# The case, and what stands in the error for the injection over GraphQL.
ANSWERS: dict[str, dict[str, Any]] = {
    "error-without-status": {},
    # Nothing of it may be printed.
    "error-with-text": {"status": "eyJ of an answer"},
}
# What may never be in the output: a token, an address of a person or of a client.
PRIVATE = re.compile(r"eyJ|@example|2001:db8|token=|[0-9a-f]{8}-[0-9a-f]{4}-")
# The case, and the steps that fail in it. No name: every step passes.
CASES: dict[str, tuple[str, ...]] = {
    "good": (),
    # The routes before the owner opened three calls to users without a role.
    "role-for-all": (
        "photo of the own account",
        "photo of the other account",
        "sign-out",
        "old token after the sign-out",
    ),
    "open-rest": ("REST routes without a role",),
    "open-path": ("path outside the list",),
    "open-method": ("method outside the list",),
    "error-without-status": ("injection in GraphQL",),
    "error-with-text": ("injection in GraphQL",),
    # The sign-out works, but its answer gets lost. The removal must sign in again.
    "lost-sign-out": ("sign-out",),
    "wide-cors": ("preflight of a foreign origin",),
    "no-limit": ("request limit",),
    "lost-address": ("request limit spares others",),
}


def run(*argv: str, text: str | None = None, env: dict[str, str] | None = None) -> str:
    """Return the output of a command, or stop with the end of its error."""
    done = subprocess.run(  # nosec B603
        argv, input=text, capture_output=True, text=True, check=False, env=env
    )
    if done.returncode:
        raise SystemExit(f"{' '.join(argv[:8])}: {done.stderr.strip()[-800:]}")
    return done.stdout


def digest(checkout: Path) -> str:
    """Return the released image of a checkout."""
    release = yaml.safe_load((checkout / "deploy/chart/release.yaml").read_text())
    return f"ghcr.io/vilnacrm-org/{release['service']}@{release['image']['digest']}"


class Stack:
    """Both services, their stores and the control API of the gateway."""

    def __init__(self, users: Path, gateway: Path, state: Path) -> None:
        self.users, self.gateway, self.state = users, gateway, state
        self.ours = False
        self.env = {
            **os.environ,
            "CHECK_STATE": str(state),
            "CHECK_NETWORK": NETWORK,
            "CHECK_HERE": str(HERE),
            "CHECK_CONTROL_PORT": CONTROL_PORT,
            # Made for this run, as the other keys.
            "CHECK_MAIL_KEY": base64.b64encode(os.urandom(32)).decode(),
            "CHECK_USER_SERVICE_IMAGE": digest(users),
            "CHECK_GATEWAY_IMAGE": digest(gateway),
            "JWT_PUBLIC_KEYS_HOST_FILE": str(state / "keys/jwt.pem"),
            "UPSTREAM_ENDPOINTS_HOST_FILE": str(state / "endpoints.json"),
            "IAM_GATEWAY_ROUTER_URL": "",
        }

    def compose(self, name: str, *args: str) -> str:
        """Run Docker Compose for ``users`` or ``gateway`` with our overlay."""
        checkout = self.users if name == "users" else self.gateway
        overlay = "user-service.yaml" if name == "users" else "gateway.yaml"
        files = ("-f", str(checkout / "docker-compose.yml"), "-f", str(HERE / overlay))
        project = f"{NETWORK}-{name}"
        return run("docker", "compose", "-p", project, *files, *args, env=self.env)

    def up(self) -> None:
        """Start everything with new keys and empty stores."""
        # First, because it fails when another run has its stack up.
        run("docker", "network", "create", NETWORK)
        self.ours = True
        keys = self.state / "keys"
        keys.mkdir(parents=True, exist_ok=True)
        run("openssl", "genrsa", "-out", str(keys / "jwt.key"), "2048")
        public = ("-pubout", "-out", str(keys / "jwt.pem"))
        run("openssl", "rsa", "-in", str(keys / "jwt.key"), *public)
        for key in keys.iterdir():
            # The user of the image must read them; they are worth nothing elsewhere.
            key.chmod(0o644)
        endpoint = {"port": 8081, "zone": "local"}
        endpoints = {
            "iam-control": [{"address": "app", "pod": "app", **endpoint}],
            "user-service-web": [
                {"address": "user-service-web", "pod": "web", **endpoint}
            ],
            "wrong-answers": [{"address": "wrong-answers", "pod": "w", **endpoint}],
        }
        (self.state / "endpoints.json").write_text(json.dumps(endpoints))
        start = ("up", "--detach", "--no-build", "--quiet-pull")
        self.compose(
            "users", *start, "app", "outbox-relay", "mail-relay", "wrong-answers"
        )
        self.compose("gateway", *start, "app")
        bootstrap = ("run", "--rm", "--no-deps", "-T", "app", "iam-bootstrap")
        self.compose("gateway", *bootstrap, "--admin-user", ADMIN)
        self.compose("gateway", *start, "--wait", "iam-gateway")

    def down(self) -> None:
        """Remove the containers, their data and the network, if this run made them."""
        if not self.ours:
            return
        for name in ("gateway", "users"):
            self.compose(name, "--profile", "*", "down", "--volumes")
        run("docker", "network", "rm", NETWORK)

    def restart(self, settings: dict[str, str]) -> None:
        """Start the API of user-service again with other settings."""
        extra = self.state / "settings.yaml"
        extra.write_text(
            yaml.safe_dump({"services": {"app": {"environment": settings}}})
        )
        restart = ("up", "--detach", "--no-build", "--no-deps", "--wait", "app")
        self.compose("users", "-f", str(extra), *restart)

    def query(self, sql: str) -> list[str]:
        """Return the rows of a query on the database of user-service."""
        psql = ("exec", "-T", "database", "psql", "-U", "app", "app", "-Atc")
        return self.compose("users", *psql, sql).split()

    def token(self) -> str:
        """Return a token of the administrator, signed with the key of user-service."""

        def encode(part: bytes) -> str:
            return base64.urlsafe_b64encode(part).rstrip(b"=").decode()

        now = int(time.time())
        claims = {
            "iss": "vilnacrm-user-service",
            "aud": ["vilnacrm-api", "vilnacrm-iam"],
            "sub": ADMIN,
            "sid": "check",
            "jti": str(uuid.uuid4()),
            "roles": ["ROLE_USER"],
            "iat": now,
            "nbf": now,
            "exp": now + 900,
        }
        header = encode(b'{"alg":"RS256","typ":"JWT"}')
        signed = f"{header}.{encode(json.dumps(claims).encode())}"
        done = subprocess.run(  # nosec
            ["openssl", "dgst", "-sha256", "-sign", str(self.state / "keys/jwt.key")],
            input=signed.encode(),
            capture_output=True,
            check=True,
        )
        return f"{signed}.{encode(done.stdout)}"

    def control(
        self, method: str, path: str, body: Any = None, etag: str = ""
    ) -> tuple[Any, str]:
        """Call the control API as administrator; return the answer and its ETag."""
        headers = {
            "Authorization": f"Bearer {self.token()}",
            "Content-Type": "application/json",
            "Idempotency-Key": str(uuid.uuid4()),
        }
        if etag:
            headers["If-Match"] = etag
        request = urllib.request.Request(
            f"http://127.0.0.1:{CONTROL_PORT}{path}",
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers=headers,
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:  # nosec B310
                text = answer.read()
                return json.loads(text) if text else None, answer.headers["ETag"] or ""
        except urllib.error.HTTPError as error:
            detail = error.read().decode()[:400]
            raise SystemExit(f"{method} {path}: {error.code} {detail}") from error


class Policy:
    """What the route registration does in the real cluster."""

    def __init__(self, stack: Stack) -> None:
        self.stack = stack
        source = stack.gateway / "deploy/routes/test/user-service.json"
        reviewed = json.loads(source.read_text())
        self.host = reviewed["host"]
        upstream = self.upstream("user-service-web")
        self.wrong = self.upstream("wrong-answers")
        self.routes = [
            {k: v for k, v in route.items() if k != "upstream"}
            | {"upstreamId": upstream}
            for route in reviewed["routes"]
        ]
        spec = (stack.users / ".github/openapi-spec/spec.yaml").read_text()
        document = json.dumps(yaml.safe_load(spec), default=str)
        made, _ = stack.control(
            "POST", "/api/openapi-specs", {"service": SERVICE, "document": document}
        )
        stack.control("POST", f"/api/openapi-specs/{made['id']}/permissions", {})

    def upstream(self, service: str) -> str:
        """Register a target of routes and return its id."""
        made, _ = self.stack.control(
            "POST",
            "/api/upstreams",
            {
                "name": service,
                "namespace": "local",
                "service": service,
                "catalogService": SERVICE,
                "port": 8081,
                "protocol": "http1",
                "forwardCredentials": True,
            },
        )
        return str(made["id"])

    def answers(self, case: str, routes: list[dict[str, Any]]) -> None:
        """Send one route to the stand-in in the cases that need a wrong answer."""
        path = "/api/signout" if case == "lost-sign-out" else None
        if case in ANSWERS:
            path = "/api/graphql"
            error = {"message": "Internal server error", "extensions": ANSWERS[case]}
            answer = json.dumps({"data": None, "errors": [error]})
            (self.stack.state / "answer.json").write_text(answer)
        for route in routes:
            if route["pathPattern"] == path and "POST" in route["methods"]:
                route["upstreamId"] = self.wrong

    def write(self, routes: list[dict[str, Any]]) -> None:
        """Replace the routes of the host."""
        path = f"/api/route-configurations/{self.host}"
        _, etag = self.stack.control("GET", path)
        self.stack.control("PUT", path, {"routes": routes}, etag)
        time.sleep(3)


def check(host: str) -> tuple[int, str]:
    """Run the script of the chart in the image and with the arguments of the chart."""
    values = yaml.safe_load((LIBRARY / "values.yaml").read_text())
    image = values["syntheticLoad"]["image"]
    name = f"{image['repository']}@{image['digest']}"
    memory = values["gatewayCheck"]["resources"]["limits"]["memory"].removesuffix("i")
    settings = {
        "CHECK_GATEWAY_URL": "http://iam-gateway:8080",
        "CHECK_HOST": host,
        "CHECK_ORIGIN": ORIGIN,
        "CHECK_MAIL_CATCHER_URL": "http://mailpit:8025",
        "K6_LOG_OUTPUT": "none",
    }
    env = [part for item in settings.items() for part in ("-e", "=".join(item))]
    script = f"{LIBRARY / 'files/gateway-check.js'}:/check/gateway-check.js:ro"
    limits = ("--read-only", "--cap-drop", "ALL", "--memory", memory, "--tmpfs", "/tmp")
    k6 = ("run", "--quiet", "--no-usage-report", "--address", "")
    done = subprocess.run(  # nosec
        ["docker", "run", "--rm", "--network", NETWORK, *limits, *env, "-v", script]
        + [name, *k6, "/check/gateway-check.js"],
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode, done.stdout + done.stderr


def judge(case: str, code: int, output: str, left: list[str]) -> bool:
    """Print the result of a case and return whether it is the expected one."""
    failed = re.findall(r"^FAIL {2}(.+?)(?: \(.*\))?$", output, re.MULTILINE)
    expected = CASES[case]
    right = tuple(failed) == expected and (code == 0) == (not expected)
    clean = not PRIVATE.search(output)
    print(f"== {case}: exit code {code}, {len(left)} accounts left")
    print(output.strip())
    good = right and clean and not left
    print(f"== {case}: {'as expected' if good else 'NOT AS EXPECTED'}")
    return good


def routes_of(case: str, reviewed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the routes of a case, with its fault."""
    routes = json.loads(json.dumps(reviewed))
    known = {(m, r["pathPattern"]): r for r in routes for m in r["methods"]}
    if case == "role-for-all":
        for operation in WITHOUT_ROLE:
            known[operation]["anonymous"] = False
    if case == "open-rest":
        known["GET", "/api/passkeys"]["anonymous"] = True
    if case == "open-path":
        health = known["GET", "/api/health"]
        routes.append({**health, "pathPattern": "/healthz"})
    if case == "open-method":
        routes.append({**known["GET", "/version.json"], "methods": ["DELETE"]})
    if case == "wide-cors":
        for route in routes:
            route.get("cors", {"origins": []})["origins"].append(FOREIGN)
    return routes


def prove(stack: Stack, cases: list[str]) -> bool:
    """Run the cases one after the other."""
    policy = Policy(stack)
    results = []
    for case in cases:
        routes = routes_of(case, policy.routes)
        policy.answers(case, routes)
        policy.write(routes)
        stack.restart(SETTINGS.get(case, {}))
        stack.query("delete from users")
        code, output = check(policy.host)
        left = stack.query("select id from users")
        results.append(judge(case, code, output, left))
    return all(results)


def main() -> int:
    """Read the arguments, run the cases and clean up."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-service", type=Path, required=True)
    parser.add_argument("--api-gateway-service", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True, help="an empty folder")
    parser.add_argument("--keep", action="store_true", help="leave the stack running")
    parser.add_argument("cases", nargs="*", choices=[[], *CASES], default=[])
    given = parser.parse_args()
    paths = (given.user_service, given.api_gateway_service, given.state)
    stack = Stack(*(path.resolve() for path in paths))
    try:
        stack.up()
        return 0 if prove(stack, given.cases or list(CASES)) else 1
    finally:
        if not given.keep:
            stack.down()


if __name__ == "__main__":
    sys.exit(main())

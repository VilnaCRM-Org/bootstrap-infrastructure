"""The records that prove the masking of the logs, as unit tests for ``vector test``.

Prints one case for each kind of sensitive data, as JSON and as plain text, and for the
namespaces that differ. ``make test-platform-logs`` feeds them to the configuration that
is deployed. ``tests/unit/test_log_masking.py`` holds the list of the kinds and fails
when a case is missing. Every value is made up; MARK is a part that must not come out.

The values are put together here, not kept in a file, because a scanner for secrets
would take the finished text for a real one. Only the standard library.
"""

from __future__ import annotations

import json
import random
from collections.abc import Iterable, Sequence
from typing import Any

USER_POD = "user-service_user-service-web-6d6_0a1b/user-service"
TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
UUID = "0192f0c1-0000-7000-8000-0000000000"
SHA = "9f86d081884c" + "7d659a2feaa0c55a" * 3 + "0a08"
JWT = ".".join(("eyJhbGciOiJSUzI1NiJ9", "eyJzdWIiOiJNQVJLIn0", "TUFSSw"))
PEM = " ".join(("PRIVATE", "KEY"))
BEGIN, END = f"-----BEGIN {PEM}-----", f"-----END {PEM}-----"
BEARER = " ".join(("Bearer", "MARK" * 3))
GITHUB = "_".join(("ghp", "MARK" * 3))
ARGON = "$".join(("", "argon2id", "v=19", "m=65536,t=2,p=1", "MARK", "MARK"))
BCRYPT = "$".join(("", "2y", "12", "MARK" * 3))
FAILED = "query failed"
KEY_MARK = "[key]"
SECRET_MARK = "[secret]"
HOST = "x.test"
# The field behind the hidden one, as it stands in the record.
AFTER_IT = 'n\\":7'
MASKS = ("secret", "hash", "token", "phone", "mail", "key")

# Kind, the fields of the JSON record, the plain text, what must go, what must stay.
Kind = tuple[str, dict[str, Any], str, Sequence[str], Sequence[str]]
KINDS: tuple[Kind, ...] = (
    (
        "jwt",
        {"info": f"got {JWT}"},
        f"got {JWT} from peer",
        ["eyJ", "TUFSSw"],
        ["from peer"],
    ),
    (
        "token",
        {"refresh_token": "MARK-1", "info": GITHUB},
        f"{GITHUB} done refreshToken=MARK-1",
        ["MARK"],
        ["done refreshToken [secret]"],
    ),
    (
        "authorization header",
        {"headers": {"Authorization": BEARER}},
        f"authorization: {BEARER}",
        ["MARK"],
        [],
    ),
    (
        "cookie header",
        {"headers": [["cookie", "__Host-auth=MARK; a=MARK"]], "cookie": "a=MARK"},
        "Set-Cookie: __Host-auth_token=MARK; Path=/; HttpOnly",
        ["MARK"],
        [],
    ),
    (
        "password",
        {"password": "MARK x", "db_password": "MARK"},
        "--password MARK db_password=MARK two MARK; done",
        ["MARK", "two"],
        ["--password [secret]"],
    ),
    (
        "credentials in a url",
        {"dsn": "postgres://app:MARK@pg-rw.databases:5432/app"},
        "redis://default:MARK@valkey:6379/0 refused",
        ["MARK"],
        ["valkey:6379/0 refused"],
    ),
    (
        "private key",
        {"pem": f"{BEGIN}\nMARK\n{END}"},
        f"{BEGIN} MARK {END}",
        ["MARK"],
        [],
    ),
    (
        "mail address",
        {"to": "jane.mark+x@example.test"},
        "to jane.mark@example.test and jane.mark%40example.test done",
        ["jane"],
        ["done"],
    ),
    (
        "phone number",
        {"phone": "0171 555 0199", "info": "call +49 171 5550199"},
        "call +49 (171) 555-0199 or +380501234567 done",
        ["0199", "5550", "555-", "0501234"],
        ["done"],
    ),
    (
        "name of a person",
        {"first_name": "MARK", "initials": "MARK Doe", "birthDate": "1990-01-01"},
        "full_name=Jane Doe birth_date=1990-01-01 last_name=O'Mark Doe role=admin",
        ["Jane", "Doe", "1990", "Mark"],
        ["full_name [secret]"],
    ),
    (
        "passport or bank card",
        {"card_number": "4111 1111 1111 1111", "iban": "DE89 3704", "passport": 12345},
        "card_number=4111 1111 1111 1111 iban: DE89 3704, passport: AB 12345 code=500",
        ["1111", "3704", "12345"],
        ["card_number [secret]"],
    ),
    (
        "client address",
        {"client_ip": "203.0.113.9", "peer": "[2001:db8:1:2:3:4:5:6]:443"},
        "from 203.0.113.9:4711, key rl_198.51.100.77 and 2001:db8:1:2:3:4:5:6 done",
        ["113.9", "100.77", "3:4:5"],
        ["203.0.x.x:4711", "2001:db8:x", "done"],
    ),
    (
        "session id",
        {"session_id": f"{UUID}aa", "sid": "MARK"},
        f"session {UUID}aa at /sessions/{UUID}bb gone",
        ["MARK", UUID],
        ["session [secret] at /sessions [secret]"],
    ),
    (
        "credential digest",
        {"info": ARGON, "token_hash": SHA},
        f"digest {SHA} and {BCRYPT} done",
        ["MARK", "argon2id", SHA[:8]],
        ["done"],
    ),
    (
        "sha-256 of a mail address",
        {"key": f"user.email.{SHA}"},
        f"GET user.email.{SHA} signin_gen_{SHA}: timeout",
        [SHA[:8]],
        ["user.email.", "signin_gen_", ": timeout"],
    ),
    (
        "secret in a query",
        {"url": "/reset?code=MARK&token=MARK&page=2"},
        "GET /reset?code=MARK&token=MARK&page=2 500",
        ["MARK"],
        ["GET /reset?code=[secret]&token [secret]"],
    ),
)
# Other lines: name, the line, what must go, what must stay.
Line = tuple[str, str, Sequence[str], Sequence[str]]
HEADERS = [
    {"name": "Authorization", "value": "MARK"},
    {"name": "set-cookie", "value": 'a=MARK; b="MARK"'},
]
PHP_ERROR = {
    "class": "App\\User\\Token\\InvalidTokenException",
    "message": "Refresh token is expired",
    "file": "/srv/app/src/ConfirmTokenCommandHandler.php:42",
    "trace": "#0 /srv/app/src/CommandBus.php(33): App\\User\\PasswordHasher->hash()\n"
    "#1 /srv/app/vendor/MessageBus.php(70): Symfony\\Messenger\\Envelope->last()\n"
    "#2 {main}",
}
LINES: tuple[Line, ...] = (
    (
        "mask header list: names and values",
        json.dumps(
            {"message": "sent", "headers": HEADERS, "raw": '["x-api-key","MARK"]'}
        ),
        ["MARK"],
        ["sent", "Authorization"],
    ),
    (
        "mask header list: flat",
        json.dumps(
            {
                "rawHeaders": [
                    "Host",
                    "x.test",
                    "Authorization",
                    "MARK a",
                    "session-id",
                ]
                + ["MARK", "x_api_key", "MARK", "Cookie", "MARK", "x-csrf-token-v2"]
                + ["MARK", "Accept", "text/plain"]
            }
        ),
        ["MARK"],
        ["Host", HOST, "Authorization"],
    ),
    (
        "mask header list: tuples",
        """[("host", "x.test"), ("cookie", "MARK"), ('set-cookie', 'MARK')] done""",
        ["MARK"],
        ["host", HOST, "cookie [secret]"],
    ),
    (
        "mask header list: a text without its end",
        '["host","x.test","authorization","MARK',
        ["MARK"],
        [HOST],
    ),
    # Values with spaces and without quotes.
    (
        "mask spaces: a name at the end",
        "query failed full_name=Jane Doe",
        ["Jane", "Doe"],
        ["query failed full_name [secret]"],
    ),
    (
        "mask spaces: a national phone number",
        "query failed phone: 0171 555 0199",
        ["0171", "555", "0199"],
        ["query failed phone [secret]"],
    ),
    (
        "mask spaces: a card number",
        "query failed card_number=4111 1111 1111 1111",
        ["1111"],
        ["query failed card_number [secret]"],
    ),
    (
        "mask spaces: keys side by side",
        "first_name=Jane Ann last_name=Doe Roe middle_name=Kim Lee phone=0171 55 id=7",
        ["Jane", "Ann", "Doe", "Roe", "Kim", "Lee", "0171", "55"],
        ["first_name [secret]"],
    ),
    (
        "mask spaces: a name inside a JSON text",
        json.dumps({"message": "full_name=Jane Doe", "code": 7, "note": "phone: 0171"}),
        ["Jane", "Doe", "0171"],
        ["code"],
    ),
    (
        "mask spaces: a name with a comma or an escape",
        "full_name=Doe, Jane | first_name=J\\u00fcrgen Doe; done",
        ["Doe", "Jane", "rgen"],
        ["full_name [secret]"],
    ),
    # A password may hold any character.
    (
        "mask word: a password with a sign that ends other values",
        "query failed password=MA|RK passphrase: RK;MA&RK}MA two, pwd=MA,RK=MA code=7",
        ["MA", "RK", "two"],
        [FAILED],
    ),
    (
        "mask word: a password with a backslash",
        "query failed password=MA\\nRK",
        ["MA", "RK"],
        [FAILED],
    ),
    (
        "mask word: a password with an escape in a JSON text",
        json.dumps({"message": "failed password=MA\nRK", "note": 'pwd=MA"RK', "n": 7}),
        ["MA", "RK"],
        ["failed", "note"],
    ),
    ("mask key over several lines: the first line", BEGIN, [PEM], [KEY_MARK]),
    (
        "mask key over several lines: the middle line",
        "MIGHAgEAMBMGByqGSM49AgEG" + "MARK" * 10,
        ["MARK", "MIGH"],
        [KEY_MARK],
    ),
    (
        "mask key over several lines: the last line",
        "    " + "MARK" * 4 + "MA==",
        ["MARK"],
        [KEY_MARK],
    ),
    (
        "mask stack trace: a line keeps its place and loses the address",
        "    at login (/app/src/auth.rs:42:7) user=jane@example.test",
        ["jane"],
        ["    at login (/app/src/auth.rs:42:7) user="],
    ),
    (
        "keep 12 digits of the digest of an image",
        f"pull ghcr.io/x/user-service@sha256:{SHA} failed",
        [SHA[12:]],
        [f"user-service@sha256:{SHA[:12]} failed"],
    ),
    # The rest of a line behind a name goes, except these forms that name no value.
    (
        "keep the stack trace of a PHP error about a token",
        json.dumps({"level": 500, "context": {"exception": PHP_ERROR}}),
        [SECRET_MARK],
        ["InvalidTokenException", "expired", "CommandBus.php(33)", "->hash()"]
        + ["ConfirmTokenCommandHandler.php:42", "Envelope->last()"],
    ),
    (
        "keep the name of a Secret that Kubernetes does not find",
        'MountVolume failed: secret "pg-server-tls" not found (retry 3)',
        [SECRET_MARK],
        ["pg-server-tls", "not found (retry 3)"],
    ),
    (
        "keep the place in the source and hide the value behind it",
        "panicked at src/session/token.rs:42:7 with password=MARK",
        ["MARK"],
        ["panicked at src/session/token.rs:42:7 with password [secret]"],
    ),
    (
        "mask the result of a call, also when its name is kept elsewhere",
        "User::getPassword() = MARK",
        ["MARK"],
        [SECRET_MARK],
    ),
    (
        "mask the message of an exception about a token, and keep its class",
        "Uncaught App\\User\\InvalidTokenException: MARK",
        ["MARK"],
        ["InvalidTokenException [secret]"],
    ),
    (
        "mask a key that comes twice",
        '{"password":"MARK","password":null,"n":7}',
        ["MARK"],
        [AFTER_IT],
    ),
    (
        "mask limits: a long list behind a name",
        json.dumps({"a": ["pwd", *["MARK"] * 99], "n": 7}),
        ["MARK"],
        ["pwd", AFTER_IT],
    ),
    (
        "mask limits: an object with many keys and one name",
        json.dumps({"a": {**{f"k{n}": "MARK" for n in range(70)}, "pwd": 1}, "n": 7}),
        ["MARK"],
        ['a\\":\\"[secret]', AFTER_IT],
    ),
    (
        "mask limits: an object with many names",
        json.dumps({"a": {f"pwd{n}": "MARK" for n in range(20)}, "n": 7}),
        ["MARK"],
        ['a\\":\\"[secret]', AFTER_IT],
    ),
    (
        "mask limits: too many values",
        json.dumps({"a": ["MARK"] * 1100, "pwd": 1}),
        ["MARK"],
        ["[withheld: too many values]"],
    ),
    (
        "keep neighbours of 10.x hidden",
        "a 110.1.2.3 b 100.10.1.2 c 11.10.3.4 d 128.0.0.1 e 172.16.5.4 f 210.10.9.8",
        [".2.3", ".1.2 ", ".3.4", ".0.1 ", ".5.4", ".9.8"],
        ["110.1.x.x", "100.10.x.x", "11.10.x.x", "128.0.x.x", "172.16.x.x"],
    ),
)
# Each way to write a value that a rule once let through, or could. These and the names
# below are too many for `vector test`, which starts anew for each case, so
# split_lines.py sends them through the running collector.
WAYS = (
    '{"rawHeaders":["Host","x","Authorization","Bearer MARKMARKMARK"]}',
    '["x-session-id","MARK","api_key","MARK"]',
    '{"a":["my_token_v2","MARK"],"b":1}',
    '["password","MARK","secret","MARK","x"]',
    "['authorization','MARK']",
    '[\\"cookie\\",\\"MARK\\"]',
    "password=x,MARK",
    "password=x;MARK y",
    "password=x&MARK",
    "password=x}MARK",
    'password="x MARK" y',
    "password='x MARK' y",
    "password: x MARK",
    "pwd=x\\nMARK",
    'password=\\"MARK',
    "password=[MARK MARK",
    "password={MARK",
    '{"password":["MARK","MARK"]}',
    '{"password":{"a":"MARK"}}',
    "passwd=>MARK",
    "password_hash=MARK",
    "x.password = MARK",
    "password=MARK,token=MARK",
    "token=x|MARK",
    "secret=x\\nMARK",
    "cookie: MARK; MARK=MARK",
    "Cookie=MARK",
    "authorization=Basic MARKMARKMARK",
    "session_id=MARK sessid=MARK",
    "signature=MARK&x=1",
    "ALTER USER x PASSWORD 'MARK'",
    "PASSWORD $$MARK$$",
    "refresh-session token: MARK",
    "user-session password: MARK",
    "set-cookie Authorization: MARK",
    "session: token: MARK",
    'password: Some("MARK")',
    'token = Secret("x MARK")',
    '["password"]=> string(4) "MARK"',
    "run --password 'x MARK' --n 7",
    'run --api-key="x MARK" y',
    "db_pass=x&MARK",
    "pass=x;MARK",
    "secret=x,MARK",
    "signing_key=x&MARK",
    json.dumps({"body": json.dumps({"password": 'x"MARK'})}),
    "INFO " + json.dumps({"body": json.dumps({"password": 'x"MARK'})}),
    "ALTER USER x PASSWORD E'MARK'",
    "ALTER USER x PASSWORD U&'MARK'",
    '{"password=MARK":""}',
    '{"body":{"a=1&token=MARK":1}}',
    "App\\token=MARK",
    "InvalidTokenException: MARK",
    "db_pass1=MARK",
    "user_passcode: MARK",
    "userSid=MARK",
    "\x1b[3mpass\x1b[0m=MARK",
)
# Every name of a secret goes through every form.
NAMES = (
    "password passwd db_password passphrase pwd db_pass pass sid otp csrf private_key "
    "ENCRYPTION_KEY enc-key signing_key master_key jwt_key app_key access-key auth_key "
    "x-auth-key api_key apikey X-Api-Key client_secret SECRET_VALUE token refreshToken "
    "authorization cookie set-cookie credentials signature session session_id "
    "session-id sessid"
).split()
FORMS = (
    "{}=MARK",
    "{}: MARK",
    "'{}' => 'MARK'",
    '{{"n":1,"{}":"MARK"}}',
    '{{"note":"{{\\"{}\\":\\"MARK\\"}}"}}',
    '["host","x","{}","MARK","accept"]',
    '{{"name":"{}","value":"MARK"}}',
    '[("host", "x"), ("{}", "MARK")]',
    "run --{} MARK",
)
# One name before another: the first must not take the second for its value. Fields with
# spaces in the value have a rule of their own, so two of them are here too.
CHAINS = ("{}: {}: MARK", "{} {}: MARK", "{}={}=MARK", "{}: {} = MARK", "--{} {}=MARK")
CHAINED = (*NAMES, "phone", "full_name")
# What an incident needs. No rule may touch these.
KEPT = {
    "the text of an error": "ERROR sqlx::pool: timed out waiting for an open "
    "connection after 5.003s (os error 110)",
    "addresses of pods, nodes and the program": "dial tcp 10.42.1.17:5432: refused, "
    "node 10.89.0.2, via 127.0.0.1:8080 and 10.43.0.10:53",
    "ids and times": f"trace_id={TRACE} span=00f067aa0ba902b7 pod web-56fccf575d-abcde "
    "at 2026-12-28T10:00:00.123456789+04:00 "
    "rev e96bf6878c0a1b2c3d4e5f60718293a4b5c6d7e8",
    "the short digest of an image": f"pull ghcr.io/x/web@sha256:{SHA[:12]} failed",
    "numbers": "offset 1766912345678 +100 lag 12 +1 day, 3 of 5, version 1.2.3, 9.5 %",
    "names of settings without a value": "the token is expired, the session has ended, "
    "password reset sent, phone verified",
}
PODS = (
    "edge_traefik-7d9_0a1b/traefik",
    "cloudflared_cloudflared-7d9_0a1b/cloudflared",
    "kafka_kafka-0_0a1b/kafka",
    "valkey_valkey-0_0a1b/valkey",
    "kube-system_coredns-5b7_0a1b/coredns",
    "api-gateway_iam-gateway-1_0a1b/iam-gateway",
    "new-service_web-1_0a1b/web",
)
# A decision of the gateway. iam-control reads it back from the store, field by field.
DECISION = {
    "kind": "record",
    "lane": "audit",
    "decision_id": f"{UUID}ab",
    "reason": "token_expired",
    "permission_key": "user|session|read",
    "denied": ["session|write", "password|reset"],
    "subject_kind": "session",
    "subject_id": f"{UUID}cd",
    "caller_digest": SHA[:12],
    "upstream": "user-service",
    "status": 403,
    "client_address": "203.0.113.9",
}
# The access line of the gateway that scripts/api_address_probe.py reads back after it
# went through the collector: each client address and the one form that the store holds.
PROBE_ID = "address-probe-0123456789abcdef"
ADDRESSES = (
    ("203.0.113.7", "203.0.x.x"),
    ("2001:db8:1234:5678::1", "2001:db8:xx"),
    ("2001:db8:1:2:3:4:5:6", "2001:db8:x"),
    ("2001::5", "2001:x"),
)


def access_line(name: str, address: str) -> str:
    """The access line of the gateway: collected_line in its collected_sink.rs."""
    line = {
        "kind": "record",
        "lane": "audit",
        "method": "GET",
        "host": "api.vilnacrm.com",
        "route_template": "/api/users",
        "status": 401,
        "request_id": name,
        "subject_id": None,
        "decision": "deny",
        "reason": "credential_missing",
        "caller_digest": "0a1b2c3d",
        "client_address": address,
    }
    return json.dumps(line)


def read_back(title: str, sent: str, stored: str, gone: str) -> Any:
    """A case: the store holds exactly this JSON of the line of the gateway."""
    same = f"assert_eq!(parse_json!(.message), parse_json!({quoted(stored)}))"
    checks = ["text = encode_json(.)", same]
    checks.append(f"assert!(!contains(text, {quoted(gone)}), text)")
    return case(title, sent, PODS[5], checks)


# Pieces for random lines. None of them, in any order, may bring MARK out.
BEFORE = ("", "x ", "ERROR [n=1] ", "\\n", "\\\\t", "a\\r\\n", '"', '\\"', "{", "db.")
BEFORE += ("X_", "(", "App\\", "\\", "user", "my-", "\x1b[3m", "\\u001b[0m")
BETWEEN = ("=", ": ", ":", " = ", " => ", "] => ", '"]=>', " -> ", "->", " | ")
BETWEEN += ("|", "/")
BETWEEN += ("%3D", " is: ", " was = ", "\\n: ", "\\t=", "(", "[", "<", "{", "&", ",")
BETWEEN += (";", " : ")
WRAPS = ("{}", "Some({})", 'Secret("{}")', 'string(4) "{}"', "[{}", "<{}>", '\\"{}\\"')
WRAPS += ("'{}'", "`{}`", "$${}$$", "E'{}'", "&{}", 'Ok(Some("{}"))')
WRAPS += (" \\n {}", "b'{}'")
# The text forms of SQL and of some languages, right behind a name.
PREFIXED = (" E'{}'", " U&'{}'", " N'{}'", " b'{}'", ' X"{}"', " $${}$$", ' "{}"')
SIGNS = ("", " ", "|", "&", ";", ",", "}", ")", "]", '"', "'", "\\", "\\n", ": ", "=")
SIGNS += (".", "!", "#")
TAILS = ("", " done", ", n=7", "; x: MARK", '", "n": 7}', "\\nMARK", " token MARK")


def shaped(rng: random.Random, name: str, value: str) -> Any:
    """A document with a value under the name of a secret, in one of the usual forms."""
    forms = [value, [value, 1], {"a": {"b": value}}, [[value]], [{"c": value}]]
    held = rng.choice(forms)
    return rng.choice(
        [
            {name: held},
            {"a": [{"b": {name: held, "n": 1}}]},
            {"name": name, "value": held},
            [{"key": name, "n": 1, "val": held}],
            {"level": "x", "header": name, "value": held},
            ["x", name, held, value],
            {"args": ["run", f"--{name}", value]},
            {"msg": f"{name}={value}"},
            {f"{name}={value}": held},
            {"a": [{f"x=1&{name}={value}": 1}]},
        ]
    )


def random_lines(count: int = 6000) -> list[str]:
    """Made-up lines, the same in each run: free texts, and documents in documents."""
    rng = random.Random(356)  # nosec B311 - made-up lines
    found = []
    for number in range(count):
        name = rng.choice(CHAINED)
        value = "".join(rng.choice(["MARK", "x", *SIGNS]) for _ in range(4)) + "MARK"
        text = rng.choice(BEFORE) + name + rng.choice(BETWEEN)
        text += rng.choice(WRAPS).format(value) + rng.choice(TAILS)
        if number % 5 == 0:
            text = rng.choice(BEFORE) + name + rng.choice(PREFIXED).format(value)
        flag = f"run --{name} {rng.choice(WRAPS).format(value)}{rng.choice(TAILS)}"
        document = rng.choice([shaped(rng, name, value), {"msg": text}, [text], flag])
        for _ in range(rng.randrange(4)):
            document = {rng.choice(["body", "msg", "n"]): json.dumps(document)}
        inner = document if isinstance(document, str) else json.dumps(document)
        found.append([text, inner, f"INFO got {inner}"][number % 3])
    return found


def related(count: int = 3000) -> list[str]:
    """Names of secrets with other letters and digits around them.

    Nobody can list every such name, so these lines are only compared: what the rules
    before hid must stay hidden (masking_compare.py).
    """
    rng = random.Random(994)  # nosec B311 - made-up lines
    letters = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789__--"
    found = []
    for _ in range(count):
        front, back = (
            "".join(rng.choice(letters) for _ in range(rng.randrange(4)))
            for _ in range(2)
        )
        name = rng.choice([str.lower, str.upper, str])(rng.choice(NAMES))
        found.append(rng.choice(FORMS).format(front + name + back))
    return found


# Values that have a form of their own, each directly after an escape.
LOOKS = (JWT, "203.0.113.9", "jane@example.test", GITHUB, BEARER)
LOOKS += ("2001:db8:1:2:3:4:5:6",)
LOOKS_GONE = ("eyJ", "113.9", "jane", "3:4:5")


def escaped() -> list[str]:
    """Values with a known form behind escapes, one to three levels deep."""
    found = []
    for look in LOOKS:
        for sign in ("\n", "\t", "\r\n"):
            text = f"a{sign}{look} b"
            for _ in range(3):
                text = json.dumps({"msg": text})
                found += [text, f"INFO {text}"]
    return found


def named() -> list[str]:
    """Every line that split_lines.py sends through the running collector."""
    chains = [
        chain.format(first, second)
        for first in CHAINED
        for second in CHAINED
        for chain in CHAINS
    ]
    forms = [form.format(name) for name in NAMES for form in FORMS]
    return [*WAYS, *forms, *chains, *random_lines(), *escaped()]


def quoted(text: str) -> str:
    """A raw text of VRL."""
    if "'" in text:
        raise ValueError(f"no raw text of VRL can hold this: {text}")
    return f"s'{text}'"


def case(name: str, text: str, pod: str, checks: Iterable[str]) -> Any:
    """One test: a line in the form of the container runtime, and the checks."""
    record = {
        "insert_at": "container_lines",
        "type": "log",
        "log_fields": {
            "file": f"/var/log/pods/{pod}/0.log",
            "message": f"2026-12-28T10:00:00Z stdout F {text}",
        },
    }
    condition = {"type": "vrl", "source": "\n".join([*checks, "true"])}
    output = {"extract_from": "container_lines", "conditions": [condition]}
    return {"name": name, "inputs": [record], "outputs": [output]}


def judged(
    name: str,
    line: str,
    gone: Iterable[str],
    stay: Iterable[str],
    pod: str = USER_POD,
) -> Any:
    """A case that names what must be gone from the record and what must be there."""
    checks = ["text = encode_json(.)", 'assert_eq!(.mask, "1")']
    checks += [f"assert!(!contains(text, {quoted(part)}), text)" for part in gone]
    checks += [f"assert!(contains(text, {quoted(part)}), text)" for part in stay]
    return case(name, line, pod, checks)


def cases() -> list[Any]:
    """Every case, in the order of this file."""
    found = []
    for kind, fields, plain, gone, stay in KINDS:
        record = {"level": "error", "trace_id": TRACE, "message": FAILED}
        text = json.dumps({**record, **fields}, separators=(",", ":"))
        always = [FAILED, TRACE]
        found.append(judged(f"mask {kind}: json", text, gone, always))
        text = f"query failed trace_id={TRACE} {plain}"
        found.append(judged(f"mask {kind}: text", text, gone, [*always, *stay]))
    found += [judged(name, line, gone, stay) for name, line, gone, stay in LINES]
    line = "WARN timeout client=203.0.113.9 user=jane@example.test token=MARK"
    found += [
        judged(
            f"mask in {pod.split('_')[0]}",
            line,
            ["113.9", "jane", "MARK"],
            ["WARN timeout client=203.0.x.x", "token [secret]"],
            pod,
        )
        for pod in PODS
    ]
    masks = [f"[{mask}]" for mask in MASKS]
    found += [
        judged(f"keep {name}", line, [*masks, "x.x"], [line])
        for name, line in KEPT.items()
    ]
    sent = json.dumps(DECISION, separators=(",", ":"))
    wanted = sent.replace("203.0.113.9", "203.0.x.x")
    same = f"assert_eq!(parse_json!(.message), parse_json!({quoted(wanted)}))"
    checks = ["text = string!(.message)", same]
    checks.append(f"assert!(contains(text, {quoted('203.0.x.x')}), text)")
    name = "keep a decision of the gateway, which iam-control reads back"
    found.append(case(name, sent, PODS[5], checks))
    for own, short in ADDRESSES:
        sent, stored = access_line(PROBE_ID, own), access_line(PROBE_ID, short)
        found.append(read_back(f"keep the probe's line: {own}", sent, stored, own))
    # An older name of a field of the gateway: its value goes, the address stays short.
    own, short = ADDRESSES[0]
    older = ("caller_digest", "credential_digest_prefix")
    sent = access_line(PROBE_ID, own).replace(*older)
    stored = access_line(PROBE_ID, short).replace(*older)
    stored = stored.replace("0a1b2c3d", SECRET_MARK)
    found.append(read_back("mask the older digest field", sent, stored, "0a1b2c3d"))
    # Both are labels next to the masked text, so no free text may get there.
    for form, trace in (("a word", "MARKMARK12"), ("a UUID", f"{UUID}01")):
        text = json.dumps({"trace_id": trace, "level": "MARKER", "message": FAILED})
        checks = ["assert!(!exists(.trace_id) && !exists(.level))"]
        found.append(
            case(f"drop a trace id or level that is {form}", text, USER_POD, checks)
        )
    return found


if __name__ == "__main__":
    print(json.dumps({"tests": cases()}, indent=1))

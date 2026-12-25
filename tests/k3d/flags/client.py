"""Asks the relay from a pod of a service and prints one JSON line.

share <flag> <users>   part of the users with the value true, which users, and how many
                       got no value
load <flag> <seconds> [new]  evaluations with 10 connections: how many were on, off or
                       without an answer, and the latency;
                       with "new" each request opens a connection. The line "started"
                       comes first, when every connection had an answer
get <url>              status of one GET, or the kind of the failure
post <url> [key]       the same for one POST, with an API key when given
"""

import http.client
import json
import sys
import threading
import time
import urllib.parse

RELAY = "flags.flags.svc.cluster.local"


def ask(connection: http.client.HTTPConnection, flag: str, user: str) -> bool | None:
    """Return the flag, or None when no value comes: a service then uses its default."""
    body = json.dumps({"context": {"targetingKey": user}})
    path = f"/ofrep/v1/evaluate/flags/{flag}"
    try:
        connection.request("POST", path, body, {"Content-Type": "application/json"})
        answer = json.loads(connection.getresponse().read())
        value = answer.get("value")
        return value if isinstance(value, bool) else None
    except (OSError, ValueError, http.client.HTTPException):
        connection.close()
        return None


def load(flag: str, seconds: float, new: str = "") -> dict[str, object]:
    run = f"load-{time.time():.0f}"
    times: list[float] = []
    failed: list[bool | None] = []
    begun: set[int] = set()

    def work(number: int) -> None:
        connection = http.client.HTTPConnection(RELAY, 1031, timeout=5)
        end, count = time.time() + seconds, 0
        while time.time() < end:
            start = time.time()
            answer = ask(connection, flag, f"{run}-{number}-{count}")
            if answer:
                times.append(time.time() - start)
                begun.add(number)
            else:
                failed.append(answer)
            count += 1
            if new:
                connection.close()
            time.sleep(0.02)

    threads = [threading.Thread(target=work, args=(number,)) for number in range(10)]
    for thread in threads:
        thread.start()
    while len(begun) < len(threads) and any(thread.is_alive() for thread in threads):
        time.sleep(0.05)
    if len(begun) == len(threads):
        print("started", flush=True)
    for thread in threads:
        thread.join()
    times.sort()
    pick = [
        times[int(len(times) * part)] * 1000 if times else -1 for part in (0.5, 0.99)
    ]
    result = {"run": run, "answers": len(times), "off": failed.count(False)}
    result["errors"] = failed.count(None)
    return {**result, "p50_ms": round(pick[0], 1), "p99_ms": round(pick[1], 1)}


def get(url: str, method: str = "GET", key: str = "") -> dict[str, object]:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    address = urllib.parse.urlsplit(url)
    connection = http.client.HTTPConnection(address.netloc, timeout=3)
    try:
        connection.request(method, address.path, headers=headers)
        return {"status": connection.getresponse().status}
    except (OSError, http.client.HTTPException) as error:
        return {"status": 0, "error": str(error)}


command, target, *rest = sys.argv[1:]
if command == "share":
    link = http.client.HTTPConnection(RELAY, 1031, timeout=5)
    users = [f"user-{number}" for number in range(int(rest[0]))]
    values = {user: ask(link, target, user) for user in users}
    on = [user for user, value in values.items() if value]
    failed = list(values.values()).count(None)
    share = round(100 * len(on) / len(users), 2)
    print(json.dumps({"share": share, "on": on, "failed": failed}))
elif command == "load":
    print(json.dumps(load(target, float(rest[0]), *rest[1:])))
elif command == "post":
    print(json.dumps(get(target, "POST", *rest)))
else:
    print(json.dumps(get(target)))

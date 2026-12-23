"""Asks the relay from a pod of a service and prints one JSON line.

share <flag> <users>   part of the users with the value true, and which users
load <flag> <seconds>  evaluations with 10 connections: count, errors, latency
get <url>              status of one GET, or the kind of the failure
post <url> [key]       the same for one POST, with an API key when given
"""

import http.client
import json
import sys
import threading
import time
import urllib.error
import urllib.request

RELAY = "flags.flags.svc.cluster.local"


def ask(connection: http.client.HTTPConnection, flag: str, user: str) -> bool:
    """Return the flag, or False, the default in the code, when nothing answers."""
    body = json.dumps({"context": {"targetingKey": user}})
    path = f"/ofrep/v1/evaluate/flags/{flag}"
    try:
        connection.request("POST", path, body, {"Content-Type": "application/json"})
        answer = json.loads(connection.getresponse().read())
        return answer.get("value") is True
    except (OSError, http.client.HTTPException):
        connection.close()
        return False


def load(flag: str, seconds: float) -> dict[str, object]:
    run = f"load-{time.time():.0f}"
    times: list[float] = []
    errors: list[int] = []

    def work(number: int) -> None:
        connection = http.client.HTTPConnection(RELAY, 1031, timeout=5)
        end, count = time.time() + seconds, 0
        while time.time() < end:
            start = time.time()
            if ask(connection, flag, f"{run}-{number}-{count}"):
                times.append(time.time() - start)
            else:
                errors.append(1)
            count += 1
            time.sleep(0.02)

    threads = [threading.Thread(target=work, args=(number,)) for number in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    times.sort()
    pick = [
        times[int(len(times) * part)] * 1000 if times else -1 for part in (0.5, 0.99)
    ]
    result = {"run": run, "answers": len(times), "errors": len(errors)}
    return {**result, "p50_ms": round(pick[0], 1), "p99_ms": round(pick[1], 1)}


def get(url: str, method: str = "GET", key: str = "") -> dict[str, object]:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    request = urllib.request.Request(url, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=3) as answer:
            return {"status": answer.status, "body": answer.read().decode()}
    except urllib.error.HTTPError as error:
        return {"status": error.code}
    except OSError as error:
        return {"status": 0, "error": str(error)}


command, target, *rest = sys.argv[1:]
if command == "share":
    link = http.client.HTTPConnection(RELAY, 1031, timeout=5)
    users = [f"user-{number}" for number in range(int(rest[0]))]
    on = [user for user in users if ask(link, target, user)]
    print(json.dumps({"share": round(100 * len(on) / len(users), 2), "on": on}))
elif command == "load":
    print(json.dumps(load(target, float(rest[0]))))
elif command == "post":
    print(json.dumps(get(target, "POST", *rest)))
else:
    print(json.dumps(get(target)))

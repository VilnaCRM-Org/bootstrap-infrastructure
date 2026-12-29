# Proof of the firewall of the edge

`prove.py` renders `platform/addons/edge` for prod with `tests/values/waf.yaml` and starts Traefik and `components/edge-waf` in Docker with the
images, arguments, variables and limits of that render. It sends the samples of `components/edge-waf/internal/waf/testdata/requests.json` and runs by hand,
not in CI, in about a minute. It needs Docker, helm, about 1700 open files, and root to read the peak of the memory on some machines.

```bash
make prove-edge-waf
```

What stands for the real thing: a route to Traefik's own `/ping` instead of the services, and headers instead of Cloudflare. The Gateway
API and NetworkPolicies are not part of it; ED013 checks the policies in the render.

## Result on 2026-12-29

| Check | Result |
| --- | --- |
| Detection: 24 normal requests | Pass, and none is in the log |
| Detection: 15 attacks | Pass, and each is in the log with its kind |
| Log of the firewall and of Traefik | No path, query, body, token, cookie or address |
| Forged `X-Forwarded-Uri` | Hides nothing |
| Body of 64 KiB, and one byte more | 200, and 401 of Traefik |
| Firewall paused, and stopped | 200 after 1.0 s, and at once |
| 4800 bodies of 64 KiB, then 4800 cookies that are slow to inspect, from 1600 clients to 16 routers | Only 200 and 429 |
| 1600 stalled uploads of one address, and of many | Others get 200, and 429 until they end |
| Memory after all of that | Nobody was killed; the firewall held at most 71 % of its limit, Traefik 44 %. By hand, with four senders, Traefik reached 87 %, and with 9000 stalled uploads 94 %, without a kill |
| Blocking: attacks, normal requests | 403, 200 |
| SIGTERM to Traefik | It answers 200 for the 4 seconds that were looked at |

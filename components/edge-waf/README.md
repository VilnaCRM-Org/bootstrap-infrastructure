# edge-waf

One Go program: Coraza and the OWASP Core Rule Set behind the ForwardAuth of Traefik.
[Web application firewall of the edge](../../docs/edge-waf.md) says how the edge uses it, what it writes and how to switch it on.

- `GET /healthz` answers 200.
- Every other request is a question of Traefik. The method, host, path and address of the visitor come from the `X-Forwarded-*`
  headers, the body and the other headers as they are. The answer is 200, or 403 with `--mode=block` when the rules refuse it.
- What it cannot inspect gets 200 and counts as `skipped`. When Traefik has given up before the answer, it counts as `late`.

| Flag | Default | Meaning |
| --- | --- | --- |
| `--listen` | `:8080` | Address |
| `--mode` | `detect` | `detect` or `block` |
| `--max-body` | `65536` | Longest body in bytes; the same as `maxBodySize` of the middleware |
| `--hosts` | none | Names that the log may show, with commas. Any other is `other` |

`internal/waf` has the engine and the exceptions, `internal/server` the handler and the log. The build tag `no_fs_access` keeps
Coraza from needing a folder for temporary files.

```bash
make test-edge-waf
make prove-edge-waf
```

# k3d edge harness report (S26.1)

**Edge verdict: pass** (blocking criteria and H1; fail > inconclusive > pass)

| ID | Blocking | Status | Evidence | Findings | Informs |
| --- | --- | --- | --- | --- | --- |
| H1 | no | PASS | helm: v4.3.3+gcd79a89<br>k3d: v5.9.0<br>k3d_sha256: 06d8f25bc3a971c4eb29e0ff08429b180402db0f4dec838c9eac427e296800a0<br>kubectl: v1.32.13<br>gateway: ResolvedRefs=True (ResolvedRefs)<br>gateway: Accepted=True (Accepted)<br>gateway: Programmed=True (Programmed)<br>http: Accepted=True (Accepted)<br>http: ResolvedRefs=True (ResolvedRefs)<br>http: Programmed=True (Programmed)<br>https: Accepted=True (Accepted)<br>https: ResolvedRefs=True (ResolvedRefs)<br>https: Programmed=True (Programmed)<br>tls-passthrough: Accepted=True (Accepted)<br>tls-passthrough: ResolvedRefs=True (ResolvedRefs)<br>tls-passthrough: Programmed=True (Programmed)<br>cleanup: cluster deleted | - | all |
| H2 | yes | PASS | weight 25: PASS (v2=49 of 200, accepted 32..68; settled after 5.0s)<br>weight 50: PASS (v2=100 of 200, accepted 79..121; settled after 5.0s)<br>weight 100: PASS (v2=200 of 200, accepted 200..200; settled after 4.5s)<br>after promotion: PASS (v2=200 of 200, accepted 200..200; settled after 1.2s)<br>abort: PASS (v2=200 of 200; v3=0 after abort; settled after 1.3s) | - | S26.5 weights; S19.6 rollback |
| H3 | yes | PASS | IPv4: PASS (CF-Connecting-IP unchanged)<br>IPv6: PASS (CF-Connecting-IP unchanged)<br>absent: PASS (no CF-Connecting-IP, no Forwarded)<br>not an IP: PASS (CF-Connecting-IP unchanged)<br>comma list: PASS (CF-Connecting-IP unchanged) | edge does not validate CF-Connecting-IP; Cloudflare guarantees a single IP | S3.1, S16.5 |
| H4 | yes | PASS | forged with CF-Connecting-IP: PASS (CF-Connecting-IP unchanged)<br>forged without CF-Connecting-IP: PASS (no CF-Connecting-IP, no Forwarded)<br>forged alias headers: PASS (every alias header arrived in the direct control)<br>forged CF-Connecting-IP from other: PASS (refused: exit 7)<br>forged after canary: PASS (CF-Connecting-IP unchanged) | - | S3.1, S16.5 |
| H5a | yes | PASS | H5a: PASS (other to edge blocked; pre-policy other to edge HTTP 200; own-namespace control HTTP 200; post-policy other to edge refused: exit 7; cloudflared to edge HTTP 200)<br>k3s embedded NetworkPolicy controller enabled (no --disable-network-policy) | - | S3.1 NetworkPolicy |
| H5b | no | FINDING | H5b: FINDING (forged CF-Connecting-IP reached the backend) | NetworkPolicy is the only trust boundary | S16.5 |
| H6 | yes | PASS | warm-up: PASS (HTTP 200 after 4.4s)<br>apex: PASS (HTTP 200)<br>www: PASS (HTTP 200)<br>hashed asset: PASS (HTTP 200)<br>missing asset: PASS (HTTP 404)<br>unknown host: PASS (HTTP 404)<br>host with port: PASS (HTTP 200)<br>HEAD: PASS (HTTP 200)<br>allowedRoutes: PASS (accepted=False hijacked=0 errors=0 website=20 of 20)<br>website weight 25: PASS (v2=50 of 200, accepted 32..68; settled after 5.0s)<br>website weight 50: PASS (v2=100 of 200, accepted 79..121; settled after 5.0s)<br>website weight 100: PASS (v2=200 of 200, accepted 200..200; settled after 4.4s)<br>website after promotion: PASS (v2=200 of 200, accepted 200..200; settled after 1.3s) | - | S3.10, S19.5, S19.6 |
| H7a | no | FINDING | proxy v2 accept: PASS (backend saw 203.0.113.77; raw HTTP 200, first bytes 'HTTP/1.1 200 OK\nContent-Length: 457\nContent-Type: application/json\nDate: Sun, 20 Dec 2026 10:18:37 GMT\nConnection: close\n\n{"hostname":"apps-6567b6b7d7-dz2tz","ip":["127.0.0.1","::1","10.42.0.18","fe80')<br>strict without header: FINDING (HTTP 200)<br>untrusted source: PASS (backend saw x-real-ip '10.42.0.11'; raw HTTP 200, first bytes 'HTTP/1.1 200 OK\nContent-Length: 453\nContent-Type: application/json\nDate: Sun, 20 Dec 2026 10:18:42 GMT\nConnection: close\n\n{"hostname":"apps-6567b6b7d7-dz2tz","ip":["127.0.0.1","::1","10.42.0.18","fe80') | no strict PROXY mode: a trusted source may omit the header | S4.10, S16.5 |
| H7b | no | N/A | upstream PROXY v2: N/A (not available through the Gateway API path: the HTTP ServersTransport has no proxyProtocol; TCP PROXY needs IngressRouteTCP and ServersTransportTCP) | - | S16.5 |
| H7c | no | FINDING | matching SNI: PASS (backend certificate edge-spike-tls-backend)<br>unknown SNI: FINDING (certificate organisation ''; unknown SNI answered with a non-backend certificate) | unknown SNI answered with a non-backend certificate | S16.6 |
| H8 | no | PASS | report.json and report.md written | - | S26.5 |
| H9 | yes | PASS | ClusterIP: PASS (closed: refused: exit 7, refused: exit 7; control: HTTP 200, TLS handshake ok)<br>ClusterIP state: Service ClusterIP externalTrafficPolicy none, svclb 0/0 ready, edge rollout complete, 0 pending edge pods, hostPorts none<br>control state: Service LoadBalancer externalTrafficPolicy Cluster, svclb 1/1 ready, edge rollout complete, 0 pending edge pods, hostPorts none | - | S4.10, S3.1 |
| H10 | no | PASS | hostPort: PASS (HTTP 200, TLS handshake ok; Service ClusterIP externalTrafficPolicy none, svclb 0/0 ready, edge rollout complete, 0 pending edge pods, hostPorts 80,443)<br>ServiceLB externalTrafficPolicy Local: PASS (HTTP 200, TLS handshake ok; Service LoadBalancer externalTrafficPolicy Local, svclb 1/1 ready, edge rollout complete, 0 pending edge pods, hostPorts none) | - | S4.10 |
| H11 | no | PASS | replicas/pdb: PASS (replicas=2 minAvailable=1)<br>rolling restart: PASS (0 of 300 failed)<br>spread: NOT_TESTED (one node; spread not tested) | - | S3.1, S19.6 |
| H12 | no | FINDING | rotation: PASS (before 58749702cca0b567 after fa3fe0cc1f2ec3e0)<br>malformed: FINDING (listener drops invalid certificate; previous certificate not kept: served 079ff84671b0f14c; after malformed: TLS handshake ok, fingerprint 079ff84671b0f14c; https listener: ResolvedRefs=False (InvalidCertificateRef), Programmed=False (Invalid))<br>hostname: PASS (certificate SAN covers www.edge-spike.test) | listener drops invalid certificate; previous certificate not kept | S16.6, S3.2 |
| H13 | no | PASS | H13: PASS (direct probe blocked; pre-policy other to backend HTTP 200; post-policy other to backend refused: exit 7; cloudflared to edge HTTP 200) | - | S16.5 |

## Limits

- cloudflared is emulated by a stand-in pod; it is not the real tunnel
- the stand-in cannot prove that Cloudflare overwrites a client-sent CF-Connecting-IP; deferred to S3.1 and S16.11
- one k3d node: proxy spread across nodes is not tested
- Traefik cannot tie header trust to a namespace; NetworkPolicy is the trust boundary

## Run metadata

- commit_sha: 2766bffde8aeae8abdc53c4a5cf7484e0b4cf24f
- dirty: False
- run_url: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/50611676866
- started_at: 2026-12-20T10:10:42+00:00
- finished_at: 2026-12-20T10:19:49+00:00

## Versions

```json
{
  "pins": {
    "argo_rollouts": {
      "sha256": "8ba1b15e22b4d1a38b12893af295fa803a925ac456aac8dda97f7149fdddcffc",
      "url": "https://github.com/argoproj/argo-rollouts/releases/download/v1.11.0/install.yaml",
      "version": "v1.11.0"
    },
    "cluster": {
      "context": "k3d-edge-spike",
      "k3s_image": "rancher/k3s:v1.32.5-k3s1",
      "k3s_image_index_digest": "sha256:b75eac801bbc91b4584769c840f346683c7740d72f83e630088370f8e1eb2c8a",
      "name": "edge-spike"
    },
    "gateway_api": {
      "channel": "standard",
      "experimental_sha256": "e6d2d3407717f54b579b22ad4d164b6863895b3524f21250b0da0c1ff9a05d53",
      "experimental_url": "https://github.com/kubernetes-sigs/gateway-api/releases/download/v1.7.0/experimental-install.yaml",
      "sha256": "4e2602c4cbe1afbc394d86f4ac6522e1a5263b01133bba1e40a6d1a549e753a1",
      "url": "https://github.com/kubernetes-sigs/gateway-api/releases/download/v1.7.0/standard-install.yaml",
      "version": "v1.7.0"
    },
    "gatewayapi_plugin": {
      "name": "argoproj-labs/gatewayAPI",
      "sha256": "b18ffefd53416f3c630d655e938fdf5b5b38bbf724326e20a124556bb134720d",
      "url": "https://github.com/argoproj-labs/rollouts-plugin-trafficrouter-gatewayapi/releases/download/v0.18.0/gatewayapi-plugin-linux-amd64",
      "version": "v0.18.0"
    },
    "images": {
      "curl": "curlimages/curl:8.24.0@sha256:7e4453d5b75226300a567e6b7b865d8c0da503d1550bbf5cd57849d69c8d9d4c",
      "echo": "traefik/whoami:v1.12.0@sha256:c4717a8d1f0134a7444e24f881160e033991f23027c6c5a9a3f8fd22e70d1d44",
      "tls_backend": "traefik/whoami:v1.12.0@sha256:c4717a8d1f0134a7444e24f881160e033991f23027c6c5a9a3f8fd22e70d1d44",
      "website": "nginxinc/nginx-unprivileged:1.31.7-alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e"
    },
    "probe": {
      "connect_timeout_seconds": 3,
      "max_time_seconds": 5,
      "restart_requests": 300,
      "weight_requests": 200,
      "weight_sigma": 3
    },
    "schema_version": 1,
    "tools": {
      "helm": {
        "asset": "helm-v4.3.3-linux-amd64.tar.gz",
        "sha256": "6cdf79e68da335e67f615c89c9ff090ff4733dbfef5ee8fd5f93ffbdd7460656",
        "url": "https://get.helm.sh/helm-v4.3.3-linux-amd64.tar.gz",
        "version": "v4.3.3"
      },
      "k3d": {
        "asset": "k3d-linux-amd64",
        "sha256": "06d8f25bc3a971c4eb29e0ff08429b180402db0f4dec838c9eac427e296800a0",
        "version": "v5.9.0"
      },
      "kubectl": {
        "asset": "kubectl",
        "sha256": "db2ae479a63f3665d7f704ab18c0d4d4050144237980763221835b7305703c4c",
        "url": "https://dl.k8s.io/release/v1.32.13/bin/linux/amd64/kubectl",
        "version": "v1.32.13"
      }
    },
    "traefik": {
      "chart": {
        "name": "traefik",
        "repo": "https://traefik.github.io/charts",
        "sha256": "dab046af32b64911ab9be7f5406aefef7547f6a47b226362967c56577a9d4142",
        "version": "43.3.1"
      },
      "gateway_class": "traefik",
      "image": "traefik:v3.8.3",
      "image_digest": "sha256:06107e29a84b949f5c194b49407c5d09370ebc7e43d4fb1ae2b4652231cf7fb7",
      "namespace": "edge",
      "release": "traefik",
      "version": "v3.8.3"
    }
  },
  "tools": {
    "helm": "v4.3.3+gcd79a89",
    "k3d": "v5.9.0",
    "k3d_sha256": "06d8f25bc3a971c4eb29e0ff08429b180402db0f4dec838c9eac427e296800a0",
    "kubectl": "v1.32.13"
  }
}
```

## Image digests

- `curlimages/curl:8.24.0@sha256:7e4453d5b75226300a567e6b7b865d8c0da503d1550bbf5cd57849d69c8d9d4c`: `docker.io/curlimages/curl@sha256:7e4453d5b75226300a567e6b7b865d8c0da503d1550bbf5cd57849d69c8d9d4c`
- `docker.io/traefik:v3.8.3@sha256:06107e29a84b949f5c194b49407c5d09370ebc7e43d4fb1ae2b4652231cf7fb7`: `docker.io/library/traefik@sha256:06107e29a84b949f5c194b49407c5d09370ebc7e43d4fb1ae2b4652231cf7fb7`
- `nginxinc/nginx-unprivileged:1.31.7-alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e`: `docker.io/nginxinc/nginx-unprivileged@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e`
- `quay.io/argoproj/argo-rollouts:v1.11.0`: `quay.io/argoproj/argo-rollouts@sha256:33929dffd2f74bb328e16b0575c821a5afcee0c032465145b6ffd2ba491212fb`
- `rancher/local-path-provisioner:v0.0.31`: `docker.io/rancher/local-path-provisioner@sha256:80496fdeb307541007621959aa13aed41d31db9cd2dc4167c19833e0bfa3878c`
- `rancher/mirrored-coredns-coredns:1.12.1`: `docker.io/rancher/mirrored-coredns-coredns@sha256:9eb4929fd181541e7743959884000f010bcc8b1ebf8715ff0965be04509882e5`
- `rancher/mirrored-metrics-server:v0.7.2`: `docker.io/rancher/mirrored-metrics-server@sha256:dccf8474fb910fef261d31d9483d7e4c1df7b86cf4d638fb6a7d7c88bd51600a`
- `traefik/whoami:v1.12.0@sha256:c4717a8d1f0134a7444e24f881160e033991f23027c6c5a9a3f8fd22e70d1d44`: `docker.io/traefik/whoami@sha256:c4717a8d1f0134a7444e24f881160e033991f23027c6c5a9a3f8fd22e70d1d44`

# k3d edge harness report (S26.1)

**Edge verdict: pass** (blocking criteria only; fail > inconclusive > pass)

| ID | Blocking | Status | Evidence | Findings | Informs |
| --- | --- | --- | --- | --- | --- |
| H1 | no | PASS | helm: v4.3.2+g8346aaa<br>k3d: v5.9.0<br>k3d_sha256: 06d8f25bc3a971c4eb29e0ff08429b180402db0f4dec838c9eac427e296800a0<br>kubectl: v1.37.3<br>cleanup: cluster deleted | client tool version differs from pin: kubectl v1.37.3 (pin v1.32.13)<br>client tool version differs from pin: helm v4.3.2+g8346aaa (pin v4.3.3) | all |
| H2 | yes | PASS | weight 25: PASS (v2=58 of 200, accepted 32..68)<br>weight 50: PASS (v2=117 of 200, accepted 79..121)<br>weight 100: PASS (v2=200 of 200, accepted 200..200)<br>after promotion: PASS (v2=200 of 200, accepted 200..200)<br>abort: PASS (v2=200 of 200; v3=0 after abort) | - | S26.5 weights; S19.6 rollback |
| H3 | yes | PASS | IPv4: PASS (X-Real-IP equals CF-Connecting-IP)<br>IPv6: PASS (X-Real-IP equals CF-Connecting-IP)<br>absent: PASS (X-Real-IP unset)<br>not an IP: PASS (X-Real-IP equals CF-Connecting-IP)<br>comma list: PASS (X-Real-IP equals CF-Connecting-IP) | edge does not validate CF-Connecting-IP; Cloudflare guarantees a single IP | S3.1, S16.5 |
| H4 | yes | PASS | forged with CF-Connecting-IP: PASS (X-Real-IP equals CF-Connecting-IP)<br>forged without CF-Connecting-IP: PASS (X-Real-IP unset) | - | S3.1, S16.5 |
| H5a | yes | PASS | H5a: PASS (other to edge blocked; pre-policy other to edge HTTP 200; own-namespace control HTTP 200; post-policy other to edge refused: exit 7; cloudflared to edge HTTP 200)<br>k3s embedded NetworkPolicy controller enabled (no --disable-network-policy) | - | S3.1 NetworkPolicy |
| H5b | no | FINDING | H5b: FINDING (forged CF-Connecting-IP copied) | NetworkPolicy is the only trust boundary | S16.5 |
| H6 | yes | PASS | apex: PASS (HTTP 200)<br>www: PASS (HTTP 200)<br>hashed asset: PASS (HTTP 200)<br>missing asset: PASS (HTTP 404)<br>unknown host: PASS (HTTP 404)<br>host with port: PASS (HTTP 200)<br>HEAD: PASS (HTTP 200)<br>allowedRoutes: PASS (accepted=False hijacked=0 errors=0 website=20 of 20)<br>website weight 25: PASS (v2=50 of 200, accepted 32..68)<br>website weight 50: PASS (v2=93 of 200, accepted 79..121)<br>website weight 100: PASS (v2=200 of 200, accepted 200..200)<br>website after promotion: PASS (v2=200 of 200, accepted 200..200) | - | S3.10, S19.5, S19.6 |
| H7a | no | PASS | proxy v2 accept: PASS (backend saw 203.0.113.77; raw HTTP 200, first bytes 'HTTP/1.1 200 OK\nContent-Type: application/json\nDate: Thu, 17 Dec 2026 01:45:22 GMT\nContent-Length: 250\nconnection: close\n\n{"hostname":"apps-54f7684c56-46fc7","ip":["127.0.0.1","::1","10.42.0.18","fe80')<br>strict without header: PASS (error: exit 56) | - | S4.10, S16.5 |
| H7b | no | UNSUPPORTED | upstream PROXY v2: UNSUPPORTED (no PROXY field in spec.backend of the CRD) | - | S16.5 |
| H7c | no | PASS | matching SNI: PASS (backend certificate edge-spike-tls-backend)<br>unknown SNI: PASS (tls_error: exit 35) | - | S16.6 |
| H8 | no | PASS | report.json and report.md written | - | S26.5 |
| H9 | yes | PASS | ClusterIP: PASS (closed: refused: exit 7, refused: exit 7; control: HTTP 200, TLS handshake ok)<br>ClusterIP state: Service ClusterIP externalTrafficPolicy none, svclb 0/0 ready, edge rollout complete, 0 pending edge pods, hostPorts none<br>control state: Service LoadBalancer externalTrafficPolicy Cluster, svclb 1/1 ready, edge rollout complete, 0 pending edge pods, hostPorts none | - | S4.10, S3.1 |
| H10 | no | PASS | hostPort: PASS (HTTP 200, TLS handshake ok; Service ClusterIP externalTrafficPolicy none, svclb 0/0 ready, edge rollout complete, 0 pending edge pods, hostPorts 80,443)<br>ServiceLB externalTrafficPolicy Local: PASS (HTTP 200, TLS handshake ok; Service LoadBalancer externalTrafficPolicy Local, svclb 1/1 ready, edge rollout complete, 0 pending edge pods, hostPorts none) | - | S4.10 |
| H11 | no | PASS | replicas/pdb: PASS (replicas=2 minAvailable=1)<br>rolling restart: PASS (0 of 300 failed)<br>spread: NOT_TESTED (one node; spread not tested) | - | S3.1, S19.6 |
| H12 | no | FINDING | rotation: PASS (before 8a408398441cea70 after 83f81c3fa55e631e)<br>malformed: FINDING (listener drops invalid certificate; previous certificate not kept; after malformed: tls_error: exit 35, fingerprint none; https listener: Accepted=True (Accepted), Conflicted=False (NoConflicts), Programmed=False (Invalid), ResolvedRefs=False (InvalidCertificateRef))<br>hostname: PASS (certificate SAN covers www.edge-spike.test) | listener drops invalid certificate; previous certificate not kept | S16.6, S3.2 |
| H13 | no | PASS | H13: PASS (direct probe blocked; pre-policy other to backend HTTP 200; post-policy other to backend refused: exit 7; cloudflared to edge HTTP 200) | - | S16.5 |

## Limits

- cloudflared is emulated by a stand-in pod; it is not the real tunnel
- the stand-in cannot prove that Cloudflare overwrites a client-sent CF-Connecting-IP; deferred to S3.1 and S16.11
- one k3d node: proxy spread across nodes is not tested

## Run metadata

- commit_sha: 2524e8ca45e1af3cabebc66e026afd099258cf09
- dirty: False
- started_at: 2026-12-17T01:39:30+00:00
- finished_at: 2026-12-17T01:46:41+00:00

## Versions

```json
{
  "pins": {
    "agentgateway": {
      "chart": {
        "ref": "oci://cr.agentgateway.dev/charts/agentgateway",
        "sha256": "0d7b7309a12d8b0791b5b1975a27efe8cb44d73a555c92fa1ae8889d677575e5"
      },
      "crds_chart": {
        "ref": "oci://cr.agentgateway.dev/charts/agentgateway-crds",
        "sha256": "fa1ba556cf278242d8b17fe0b1f60d2fef605be973463b490ef325e573bdc106"
      },
      "gateway_class": "agentgateway",
      "namespace": "agentgateway-system",
      "policy_variant": "default",
      "version": "v1.8.1"
    },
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
    }
  },
  "tools": {
    "helm": "v4.3.2+g8346aaa",
    "k3d": "v5.9.0",
    "k3d_sha256": "06d8f25bc3a971c4eb29e0ff08429b180402db0f4dec838c9eac427e296800a0",
    "kubectl": "v1.37.3"
  }
}
```

## Image digests

- `cr.agentgateway.dev/agentgateway:v1.8.1`: `cr.agentgateway.dev/agentgateway@sha256:d6298255637ec9712b02287d7eb097dc419dd2093b0946567714b51838b9b695`
- `cr.agentgateway.dev/controller:v1.8.1`: `cr.agentgateway.dev/controller@sha256:3020537a8a54041b7fdfe011e1510d24956056ca82788beb72e9e2643f465813`
- `curlimages/curl:8.24.0@sha256:7e4453d5b75226300a567e6b7b865d8c0da503d1550bbf5cd57849d69c8d9d4c`: `docker.io/curlimages/curl@sha256:7e4453d5b75226300a567e6b7b865d8c0da503d1550bbf5cd57849d69c8d9d4c`
- `nginxinc/nginx-unprivileged:1.31.7-alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e`: `docker.io/nginxinc/nginx-unprivileged@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e`
- `quay.io/argoproj/argo-rollouts:v1.11.0`: `quay.io/argoproj/argo-rollouts@sha256:33929dffd2f74bb328e16b0575c821a5afcee0c032465145b6ffd2ba491212fb`
- `rancher/local-path-provisioner:v0.0.31`: `docker.io/rancher/local-path-provisioner@sha256:80496fdeb307541007621959aa13aed41d31db9cd2dc4167c19833e0bfa3878c`
- `rancher/mirrored-coredns-coredns:1.12.1`: `docker.io/rancher/mirrored-coredns-coredns@sha256:9eb4929fd181541e7743959884000f010bcc8b1ebf8715ff0965be04509882e5`
- `rancher/mirrored-metrics-server:v0.7.2`: `docker.io/rancher/mirrored-metrics-server@sha256:dccf8474fb910fef261d31d9483d7e4c1df7b86cf4d638fb6a7d7c88bd51600a`
- `traefik/whoami:v1.12.0@sha256:c4717a8d1f0134a7444e24f881160e033991f23027c6c5a9a3f8fd22e70d1d44`: `docker.io/traefik/whoami@sha256:c4717a8d1f0134a7444e24f881160e033991f23027c6c5a9a3f8fd22e70d1d44`

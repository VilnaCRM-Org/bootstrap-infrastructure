# Installing the platform on your own cluster

For a client who runs VilnaCRM without us (S7.9, S7.10, S23.4; issues 452, 453 and 609). It uses
only Helm and `kubectl`. Nothing of our hosting (Contabo, Cloudflare, Pulumi) is needed.

**State:** the bundle has the shared components of the platform, Kafka included. PostgreSQL
and Valkey are not in it yet; the switch table marks what is missing.

## Checklist

- [ ] Kubernetes 1.34 or newer, amd64 or arm64, and `cluster-admin` for the installation.
- [ ] The API server answers the pods on port 6443 (`kubectl get endpoints kubernetes`). The
      NetworkPolicies allow no other port, so a managed cluster with port 443 does not work yet.
- [ ] **The network plugin enforces NetworkPolicy.** k3s does by itself. Flannel alone and the
      default of some distributions do not: use Calico or Cilium. Test it as shown below. Without
      it every pod can reach every other pod, and nothing warns you.
- [ ] A default StorageClass (`kubectl get storageclass`), or the switch `storage-class`.
- [ ] Helm 3.22 or newer.
- [ ] One DNS record for each host, pointing at your load balancer or nodes.
- [ ] A copy of the bundle from the releases of our repository. It has no signature yet, and who can
      change a release can change `SHA256SUMS` too. So **compare the SHA-256 of the archive itself**
      (`sha256sum vilna-platform-bundle-<version>-<commit>.tar.gz`) with the one that we tell you over another
      channel, such as the phone. This covers the charts, the digests of all components and the key
      `cosign.pub`. The key alone is not enough: it proves only the images of our own services.
- [ ] Your own sealing key, stored offline **before** the first Secret is sealed
      (`runbooks/sealing-key.md`).
- [ ] A place outside the cluster for etcd snapshots (`runbooks/etcd-restore.md`).

## What is in the bundle

| File | For |
| --- | --- |
| `vilna-platform-<version>.tgz` | The Helm chart with all components |
| `definitions/` | Definitions of the custom resources, to apply before a component |
| `example-values.yaml` | Start of your own values file |
| `priority-classes.yaml` | The priorities of the pods, to apply before `kafka` |
| `service-namespace.yaml` | The namespace of a service, with the label that turns on the checks |
| `switches.yaml` | The values of each switch below |
| `mirror-values.yaml`, `images.txt` | Your own registry |
| `licences.md`, `sbom.spdx.json` | What you receive and under which licence |
| `runbooks/`, `offline-signatures.md`, `image-signatures.md` | Operation |

## Components

Each component is a release of its own, with its own name as release name and namespace. The chart
refuses anything else. Install them in this order:

| Component | What it does | Needed |
| --- | --- | --- |
| `namespaces` | The namespaces of the others, with the Pod Security level `restricted` (`edge` needs `privileged` with `exposure: hostPort`) | yes |
| `monitoring-crds` | Definitions of the monitoring objects | yes, before `observability` |
| `sealed-secrets` | Secrets that may lie in git | yes, after your sealing key |
| `cert-manager` | Certificates | yes |
| `edge` | Traefik and the Gateway API, the only way in | yes |
| `replicator` | Copies ConfigMaps from `cert-manager` to `edge`. It copies no Secret, so no certificate | no |
| `cloudflared` | Connector of a Cloudflare Tunnel | only with that tunnel |
| `observability` | VictoriaMetrics, Alertmanager and node metrics. `observability.nodes.count` is the number of your nodes. The dashboards are off by default (`observability.dashboards.enabled`) | recommended |
| `argo-rollouts` | Canary releases | only if a service uses them |
| `flags` | GO Feature Flag relay: answers which features are on. Only pods with the label `vilna.io/egress-flags: "true"` in a namespace with `vilna.io/tier: service` and `vilna.io/env` equal to `flags.environment` reach it | only if a service uses flags. Without it, also remove `flags` from the lists of `observability` in the values |
| `kafka` | Event bus of the services: Apache Kafka, one broker by default. See [Kafka](#kafka) | only if a service uses events. Without it, leave out `kafka` below `namespaces` and the whole block `kafka` |
| `admission-policies` | Refuses pods that break the rules of the platform | recommended |
| `policy-controller` | Checks the signature of the images of the services | optional |

## Install

1. Copy `example-values.yaml` to `my-values.yaml` and change the host, the namespaces and the address
   of the API server. The address is in the output of:

   ```bash
   kubectl get endpoints kubernetes
   ```

2. Create the namespaces:

   ```bash
   helm upgrade --install namespaces vilna-platform-<version>.tgz --create-namespace -n namespaces -f my-values.yaml --set namespaces.enabled=true --wait
   ```

3. Create the namespace of each service from `service-namespace.yaml`. Its label
   `vilna.io/tier: service` turns on the image and signature checks: a namespace without it is **not
   checked**. Its RoleBinding lets the edge read the routes. The edge serves nothing until it may
   read every namespace of `edge.traefik.providers.kubernetesGateway.namespaces`.

   **Traefik can read every Secret of a namespace with this RoleBinding.** Put no Secret into it. List
   the namespace in `admission-policies.routeSecrets.namespaces`: with the switch
   `admission-policies: Deny` a Secret is then refused there. A service that needs a Secret gets no
   route yet: take the RoleBinding out of its file, and its namespace out of the lists of the edge
   ([Kafka](#kafka) shows how).

   ```bash
   kubectl apply -f service-namespace.yaml
   ```

4. Bring your sealing key into the cluster (`runbooks/sealing-key.md`).

5. Install the next component of the table, then the one after it. If the folder `definitions` has a
   file for the component, apply it first. Helm cannot create a definition and an object of it in one
   step, and takes these over afterwards. For example:

   ```bash
   kubectl apply --server-side -f definitions/cert-manager.yaml
   ```

   ```bash
   helm upgrade --install cert-manager vilna-platform-<version>.tgz --create-namespace -n cert-manager -f my-values.yaml --set cert-manager.enabled=true --wait
   ```

   `--create-namespace` does nothing where the namespace exists. It is needed for the components
   without pods, such as `monitoring-crds`.

   `policy-controller` checks its own policies. Its first installation therefore ends with
   `no endpoints available`. Wait for the pod and run the same command once more:

   ```bash
   kubectl -n policy-controller rollout status deployment policy-controller
   ```

6. Turn on an issuer (switch `tls-issuer`) only once `cert-manager` runs: it checks each issuer.

To update, run the same commands with the new bundle, the definitions first. To remove a component, run `helm uninstall`.
Do not uninstall `cert-manager`, `sealed-secrets` or `argo-rollouts` while something uses them: with
the definitions go all their objects.

With `admission-policies: Deny` the cluster refuses to delete the definitions of `edge` and `monitoring-crds`,
the namespaces of `namespaces` and the StatefulSet `kafka`, and `helm uninstall` stops halfway. Approve each of them before, for example:

```bash
kubectl annotate crd <name> vilna.io/delete-approved=true
```

```bash
kubectl -n kafka annotate statefulset kafka vilna.io/delete-approved=true
```

The volume of Kafka stays until you delete it or the namespace `kafka`.

## Kafka

Do this before you install the component `kafka`, that is after `flags` in the order above.

1. Make your own cluster ID and put it into `kafka.clusterId`. It can never change after the first
   start. The ID of `example-values.yaml` is only an example:

   ```bash
   openssl rand -base64 16 | tr '+/' '-_' | tr -d '='
   ```

   If the ID begins with `-`, make another one.

2. Create the priorities of the pods:

   ```bash
   kubectl apply -f priority-classes.yaml
   ```

3. The controller of `sealed-secrets` must be allowed to write into the namespace `kafka`. The switch
   `messaging` in `switches.yaml` shows the value: `sealed-secrets.sealed-secrets.additionalNamespaces`
   with `kafka` in it. Update the release `sealed-secrets` with it.

4. Seal two Secrets for the namespace `kafka`. `kafka-admin` has the key `password`: 24 to 128
   letters and digits. `kafka-tls` has `tls.crt`, `tls.key` and `ca.crt`. The subject of the
   certificate is exactly `CN=kafka`, it is valid for server and client, and its names are
   `kafka.kafka.svc`, `kafka.kafka.svc.cluster.local` and `*.kafka-headless.kafka.svc.cluster.local`.
   [Renew](#renew-the-secrets-of-kafka) it before it ends; nothing does that for you.

   The bundle does not install these two. Apply the sealed files yourself:

   ```bash
   kubectl apply -f <sealed-kafka-admin>.yaml -f <sealed-kafka-tls>.yaml
   ```

   Go on only when both Secrets exist. Kafka cannot start without them:

   ```bash
   kubectl -n kafka get secret kafka-admin kafka-tls
   ```

For three brokers set `kafka.replicas: 3` before the first start. You need three nodes.

The image `kafka-exporter` in the list of images gives metrics about partitions that miss a copy. It is off,
and Kafka works without it. To switch it on:

1. Seal a Secret `kafka-exporter` with the key `password`, 24 to 128 letters and digits, for the namespace
   `kafka`, and apply it.
2. Set `kafka.exporter.enabled: true` and update the release `kafka` with `--timeout 20m`. A Job makes the user
   of the exporter within about 10 minutes. Until then the exporter restarts, and Helm waits for it. No broker
   restarts.
3. When Kafka has its first topic, add `{namespace: kafka, ports: [9308]}` to `observability.targets` and update
   the release `observability`. Earlier, the alert for missing metrics would fire.

To renew its password, apply the new Secret, wait until the next Job of `kafka-exporter-user` is complete, and restart
the Deployment `kafka-exporter`.

A service brings its own part: a Job `provision-<service>-<hash>` creates its topics and its user in Kafka.
It exists only in a second release of the service chart, `<service>-kafka` in the namespace `kafka` with the
same values; the release in the namespace of the service does not contain it.
**It accepts only the services, users and topics that the bundle lists**: the ConfigMap `kafka-grants` shows
them. For any other name the Job stops before it changes anything. No value adds one, and the next update
overwrites a change of the ConfigMap. So ask us for a bundle with your service in it before you install it.
The Job changes nothing in Kafka when nothing is new. Its password is the
Secret `kafka-user-<service>` in the namespace `kafka`. Argo CD runs the Job in each release. **Helm
runs it again only when its name is new or the Job is gone.** The name changes with the values and the version
of the service chart, but not with the grants of the bundle, and before library chart 0.14.0 it never changes
(`provision-<service>`). So delete the Job before each `helm upgrade` of that second release. Its label finds it
under every name, and `foreground` waits until its pods are gone, so that an old one writes nothing after the
new one:

```bash
kubectl -n kafka delete job -l app.kubernetes.io/name=<service> --cascade=foreground
```

Then wait until the new one has ended:

```bash
kubectl -n kafka wait --for=condition=Complete --timeout=300s job -l app.kubernetes.io/name=<service>
```

The Job can succeed while the service still cannot reach Kafka, because NetworkPolicy lets in only marked
pods. Three settings of the service open the way; the bundle sets none of them:

- `egress.classes` with `kafka` in it, in the values of the service. It gives the pods the label
  `vilna.io/egress-kafka: "true"`.
- The label `vilna.io/tier: service` on the namespace of the service.
- The label `vilna.io/env` on the same namespace, with the value of `kafka.clientEnv` (`prod` if you set none).

The service also needs the certificate of your authority (`ca.crt` of `kafka-tls`), which is public, and its
own copy of the password: the Secret `kafka-user-<service>` in its namespace. Sealed Secrets writes only into
the namespaces of `sealed-secrets.sealed-secrets.additionalNamespaces`. So add the namespace of the service
there and update the release `sealed-secrets` before you install the service. The namespace must exist, or the
controller does not start.

**Such a service gets no route yet, and the edge must lose its access before the password arrives.**
Otherwise Traefik can read it. Do this before you add the namespace to `additionalNamespaces`:

1. Take the namespace out of `edge.gateway.listeners` and of
   `edge.traefik.providers.kubernetesGateway.namespaces`, and update the release `edge` if it is installed.
   Do this first: without access to a namespace of its list, the edge serves nothing. If no namespace with a
   route is left, the release `edge` cannot be updated: uninstall it instead ([Install](#install), the end), and
   install it again with your first route.
2. Delete the RoleBinding that came with `service-namespace.yaml`, and take it out of your copy of the file:

   ```bash
   kubectl -n <service> delete rolebinding edge-traefik --ignore-not-found
   ```

3. Leave the namespace out of `admission-policies.routeSecrets.namespaces`, or the Secret is refused there.

**Whoever may change anything in the namespace `kafka` is an administrator of Kafka.** That covers
creating or changing a workload of any kind, changing a ConfigMap (they hold the scripts and the rights
of the services), `kubectl exec` and reading a Secret: each leads to the password of the administrator or to the key
of the brokers, which has the same rights. The bundle does not turn on the policy that limits the Jobs to
our own script, because that policy names our namespaces. So give these rights only to the person or
tool that installs releases.

### Renew the Secrets of Kafka

The brokers read both Secrets only when they start. A new Secret alone changes nothing in Kafka.

A new sealed file takes a moment to become the new Secret. **Always wait for that before the next step**,
or the next step reads the old value. This command prints a number and no secret. Run it before you
change the sealed Secret and again afterwards, until the number is another one:

```bash
kubectl -n <namespace> get secret <name> -o jsonpath='{.metadata.resourceVersion}'
```

- **Certificate from the same authority** (`ca.crt` stays the same): apply the new sealed `kafka-tls`, wait
  for the Secret and restart the brokers. Without the restart they use the old certificate until it ends,
  and then no service can connect. With one broker, events wait during the restart:

  ```bash
  kubectl -n kafka rollout restart statefulset/kafka
  ```

  ```bash
  kubectl -n kafka rollout status statefulset/kafka
  ```

- **Certificate from another authority** (`ca.crt` changes, also with each new self-signed certificate): in
  one step, old and new brokers refuse each other, and the services refuse the new brokers. So do it in
  three steps. Each one ends with a restart of the brokers as above, and the next begins only when all are ready:

  1. Put both authorities into `ca.crt`, the old and the new one after the other, and keep `tls.crt` and
     `tls.key`. Give the services the same `ca.crt` and restart their pods.
  2. Change `tls.crt` and `tls.key` to the new certificate. Check that the services still connect.
  3. Take the old authority out of `ca.crt`, in Kafka and in the services, and restart the pods of the services
     too. Until then they still trust the old one.

  If a restart stops at a broker that does not become ready, apply the sealed `kafka-tls` of the step before,
  wait for the Secret and delete the pod of that broker. It then starts with the old files.

- **Password of the administrator:** set the new one in Kafka first and only then change the Secret
  `kafka-admin`. In the other order the old password stays valid and every Job is locked out. After a leak
  do both at once. Only one person at a time may do this, because the command uses fixed files on `kafka-0`.
  Create the new password in a file that only you can read:

  ```bash
  (umask 077; openssl rand -hex 20 > new-password)
  ```

  The next command needs no old password, because it uses the key of the broker:

  ```bash
  kubectl -n kafka exec -i kafka-0 -- bash -c '
    set -euo pipefail
    umask 077
    password="$(cat)"
    [[ "$password" =~ ^[A-Za-z0-9]{24,128}$ ]] || { echo "24 to 128 letters and digits" >&2; exit 1; }
    trap "rm -f /run/kafka/new-client /run/kafka/new-scram" EXIT
    printf "%s\n" security.protocol=SSL ssl.keystore.type=PEM ssl.truststore.type=PEM \
      ssl.keystore.location=/run/kafka/keystore.pem ssl.truststore.location=/run/kafka/truststore.pem > /run/kafka/new-client
    echo "SCRAM-SHA-512=iterations=8192,password=$password" > /run/kafka/new-scram
    KAFKA_HEAP_OPTS=-Xmx128m /opt/kafka/bin/kafka-configs.sh \
      --bootstrap-server kafka-0.kafka-headless.kafka.svc.cluster.local:9094 --command-config /run/kafka/new-client \
      --alter --entity-type users --entity-name admin --add-config-file /run/kafka/new-scram
  ' < new-password
  ```

  Then seal the new `kafka-admin`, delete the file, apply the sealed Secret and wait for it. Release no
  service in between: its Job would still use the old password.

  A connection that is already open keeps its rights for up to an hour. After a leak, restart the brokers
  as above, which ends it, and check that nobody added users or rights in the meantime.
- **Password of a service:** it exists twice, in the namespace `kafka` and in that of the service. Seal the
  same new password for both: `kafka.sealedUsers.platform` and `kafka.sealedUsers.service`. Check first that
  `additionalNamespaces` of `sealed-secrets` has both namespaces: otherwise the password changes in Kafka and
  never reaches the service. Then, with Helm:

  1. Update the release `<service>-kafka` and wait for the Secret `kafka-user-<service>` in `kafka`. This may
     already start a Job, which reads the old password or the new one.
  2. Delete the Job of the service, update the same release once more and wait for the new Job, with the
     commands of [Kafka](#kafka). Only this Job surely reads the new password and sets it in Kafka.
  3. Update the release of the service, wait for the Secret `kafka-user-<service>` in its namespace and
     restart its pods.

  From step 1 until the end of step 3 the service may be unable to open a new connection. Do the steps right
  after each other, and let only one person at a time change this password. At the end check that the new pods
  connect to Kafka: their log must not show `SaslAuthenticationException` or another refused login. If it does, the two copies differ.
  Seal one new password for both and start again at step 1.

## Test that NetworkPolicy works

```bash
kubectl create namespace netpol-test
```

```bash
kubectl -n netpol-test run server --image=docker.io/library/alpine:3.22.8 --port=8080 -- nc -lk -p 8080 -e echo ok
```

```bash
kubectl -n netpol-test expose pod server --port=8080
```

This must print `ok`:

```bash
kubectl -n netpol-test run before --rm -i --restart=Never --image=docker.io/library/alpine:3.22.8 -- nc -w 5 server 8080
```

Now deny everything and try again. This must **fail** with a timeout:

```bash
kubectl -n netpol-test create -f - <<'EOF'
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: deny}
spec: {podSelector: {}, policyTypes: [Ingress]}
EOF
```

```bash
kubectl -n netpol-test run after --rm -i --restart=Never --image=docker.io/library/alpine:3.22.8 -- nc -w 5 server 8080
```

If it still prints `ok`, stop: install Calico or Cilium first.

```bash
kubectl delete namespace netpol-test
```

## Switches

The values go below the name of the component, for example `edge.edge.mode`. Every choice is in
`switches.yaml` with its exact values. CI renders each and checks it against the schemas.

| Switch | Default | Choices and values |
| --- | --- | --- |
| `exposure` | A tunnel: Traefik has only an internal Service | `hostPort`: first `namespaces.namespaces.edge.podSecurity: privileged`, because `restricted` forbids ports of a node, and update the release `namespaces`; then `edge.edge.mode: hostPort`, `edge.traefik.ports.web.hostPort: 80`, `edge.traefik.updateStrategy.rollingUpdate: {maxSurge: 0, maxUnavailable: 1}`. `serviceLB`: `edge.edge.mode: serviceLB`, `edge.traefik.service.spec: {type: LoadBalancer, externalTrafficPolicy: Local}`; works with MetalLB, kube-vip, Cilium or the load balancer of a cloud |
| `tunnel-connector` | Off | `cloudflare`: install `cloudflared`. Its token is a Secret named by `cloudflared.tokenSecret` |
| `tls-issuer` | None | `cloudflare-dns01`: `cert-manager.issuers.cloudflareDns01`, needs a sealed token. `private-ca`: `cert-manager.issuers.privateCa.enabled: true`, for a closed network. HTTP-01 is not yet there: `cert-manager` has no right to create its solver |
| `storage-class` | The default class of the cluster | `named`: `observability.metrics.storageClass` |
| `signatures` | Off | `warn` or `enforce`: install `policy-controller` with `policy-controller.mode`. Needs access to `ghcr.io` and Sigstore; in a closed network check each image before you mirror it |
| `admission-policies` | `Audit`: only warns | `Deny`: `mode`, `images.mode`, `hygiene.mode` and `statefulDelete.mode` below `admission-policies`. `mode` alone leaves the others on `Audit`. `images.mode: Deny` also refuses every CronJob in a service namespace, except our synthetic load in a namespace that ends in `-test` and the CronJob `user-service-reap` of our user-service |
| `platform-images` | `Audit`: only warns | `Deny`: `admission-policies.platformImages.mode: Deny` refuses an image without a digest in **every** namespace except `kube-system`. A network or storage plugin with images by tag, for example in `calico-system`, then cannot start again after a restart, and the node has no network. Choose it only when no warning is left. If the plugin can name its image by digest, do that: it then needs no exception. Only an image by digest that comes from ECR or also has the tag `latest` goes into `platformImages.exemptions`. If the plugin allows no digest, its namespace goes into `platformImages.systemNamespaces`. The policy then checks no image there and gives no warning, so list only a namespace that holds nothing but the plugin and where only cluster administrators can create pods |
| `edge-tls` | None: end TLS in your load balancer or CDN | Not yet there. The certificate would have to be copied to `edge`, which needs a component that reads every Secret |
| `registry` | Public registries | `mirror`: see below |
| `dns` | You make the records | No component touches DNS |
| `cdn` | None | Any CDN in front of the edge works |
| `network-policy` | Always on | Your network plugin must enforce it |
| `cloud-credentials` | None | No component needs an identity of a cloud |
| `autoscaler` | None | Install your own if you need it |
| `backup-s3` | None | Not yet there, because the databases are not in the bundle. It will take any S3 store; SeaweedFS (Apache-2.0) is the one we recommend to run yourself. The backup needs a program under the GPL, and the operator of the databases needs rights in the whole cluster: whether the bundle may have both is not decided |
| `messaging` | Off | `kafka`: install `kafka`, first with its Secrets as in [Kafka](#kafka), and add `kafka` to `sealed-secrets.sealed-secrets.additionalNamespaces` |
| `flags-retriever` | `configmap`: the flag files are in `flags.retriever.definitions` | `github`: `flags.retriever.kind: github` with `sources`, `definitions: null` and `tokenSecret`, a Secret in the namespace `flags` whose key `token` holds a GitHub token that may only read these files |

## Your own registry

1. Copy every image of `images.txt`. Keep the full name behind the name of your mirror, so
   `quay.io/a/b@sha256:…` becomes `registry.example/mirror/quay.io/a/b`. For each line:

   ```bash
   cosign copy --force quay.io/a/b@sha256:<digest> registry.example/mirror/quay.io/a/b:mirrored
   ```

2. Put the name of your mirror into the values file:

   ```bash
   sed -i 's#registry.example/mirror#registry.my-company.net/vilnacrm#g' mirror-values.yaml
   ```

3. Add `-f mirror-values.yaml` after `-f my-values.yaml` in every command.

The digests stay the same, so the content cannot change on the way. The chart refuses
`global.imageRegistry` alone, because an image could then still come from outside.

Two limits: the image list of `admission-policies` accepts the services only from
`ghcr.io/vilnacrm-org`, so keep `images.mode: Audit` with a mirror, and `policy-controller` checks
only that place.

## Not tested

CI installs the example values on kind, and `exposure: hostPort` with `admission-policies: Deny`
and `platform-images: Deny` on k3d, both on amd64. A request goes through the edge to a service, over the internal
Service and not over the port of the node, and a foreign image must be refused.
Kafka runs there with one broker, and a second run of the Job of a service must change nothing.
Its Secrets are created directly there, not unsealed, so the value of the switch `messaging` for `sealed-secrets` is only rendered. Three brokers run only in our own drills, not from this bundle.
Only rendered, never run: `cloudflared`, `flags-retriever: github`, `serviceLB`, `storage-class`, the issuers, `signatures: enforce`,
arm64, an update from one bundle to the next, and managed clusters. The mirror was tried once by hand.

## Licences

`licences.md` lists every component with its version. The bundle has only licences that the Open
Source Initiative approved, and nothing under the AGPL; CI refuses anything else.

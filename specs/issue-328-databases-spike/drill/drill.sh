#!/bin/bash
# Drill of the add-on `databases` in a throwaway k3d cluster, with a local S3 store and keys
# that are made for one run and deleted at the end. README.md says what each step must prove.
# Needs docker, k3d, kubectl, helm, openssl, uv and python3 with PyYAML.
set -uo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd); R=$(cd "$HERE/../../.." && pwd); A=$R/platform/addons/databases
H=${HELM:-helm}; WORK=$(mktemp -d); export KUBECONFIG=$WORK/kubeconfig; cd "$WORK" || exit 1
k(){ kubectl -n databases "$@"; }
log(){ echo "[$(date -u +%T)] $*"; }
prim(){ k get cluster ${1:-pg} -o jsonpath='{.status.currentPrimary}'; }
psqlp(){ local c=$1 d=$2; shift 2; k exec -i $(prim $c) -c postgres -- psql -XAtq -v ON_ERROR_STOP=1 -d $d "$@"; }
ready(){ k wait --for=condition=Ready cluster/$1 --timeout=${2:-420s}; }
make_tls(){ (
umask 077; mkdir -p tls
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3 -subj /CN=spike-ca -keyout tls/ca.key -out tls/ca.crt
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj /CN=s3.store.svc -keyout tls/s3.key -out tls/s3.csr
printf 'subjectAltName=DNS:s3.store.svc,DNS:s3.store.svc.cluster.local\nextendedKeyUsage=serverAuth\n' > tls/s3.ext
openssl x509 -req -in tls/s3.csr -CA tls/ca.crt -CAkey tls/ca.key -CAcreateserial -days 3 -extfile tls/s3.ext -out tls/s3.crt
pair(){ openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3 -subj "/CN=$2" -addext "subjectAltName=DNS:$2" -addext "extendedKeyUsage=$3" -keyout tls/$1.key -out tls/$1.crt; }
pair barman-server barman-cloud serverAuth; pair barman-client barman-cloud-client clientAuth
printf %s "spike$(openssl rand -hex 4)" > tls/id.raw; openssl rand -hex 16 | tr -d '\n' > tls/secret.raw
) }
store_down(){ docker rm -f dbspike-s3 >/dev/null 2>&1; docker network rm dbspike-net >/dev/null 2>&1; }
store_up(){ (
set -e; mkdir -p c/tls c/s; cp tls/s3.crt c/tls/rustfs_cert.pem; cp tls/s3.key c/tls/rustfs_key.pem; cp tls/id.raw c/s/id; cp tls/secret.raw c/s/secret; cp tls/ca.crt c/s/ca.crt; openssl rand -base64 32 | tr -d '\n' > c/s/sse-key
printf 'export RUSTFS_ACCESS_KEY="$(cat /s/id)" RUSTFS_SECRET_KEY="$(cat /s/secret)"\nexec /usr/bin/rustfs /data\n' > c/env.sh
docker network create --subnet 10.231.7.0/24 --ip-range 10.231.7.0/25 dbspike-net >/dev/null
docker run -d --name dbspike-s3 --network dbspike-net --ip 10.231.7.250 --network-alias s3.store.svc --user $(id -u) --tmpfs /data:mode=777 --tmpfs /logs:mode=777 -v $PWD/c/tls:/tls:ro -v $PWD/c/s:/s:ro -v $PWD/c/env.sh:/env.sh:ro -e RUSTFS_ADDRESS=:443 -e RUSTFS_TLS_PATH=/tls --entrypoint sh rustfs/rustfs:latest /env.sh >/dev/null
) }
trap 'k3d cluster delete dbspike >/dev/null 2>&1; store_down; cd /; rm -rf "$WORK"; docker rmi rustfs/rustfs:latest >/dev/null 2>&1; df -h / | tail -1; date' EXIT
die(){ log "STOP: $*"; k get pods,jobs,cluster,backup 2>&1 | cut -c1-200; k get events --sort-by=.lastTimestamp 2>&1 | tail -12 | cut -c1-260; exit 1; }
room(){ [ "$(df --output=avail -BM / | tail -1 | tr -dc 0-9)" -gt 6100 ] || die "less than 6.1 GB of disk free"; }
py(){ uv run -q --no-project --with boto3 python -I "$HERE/s3.py" "$@" 2>&1 | tail -6; }
now(){ date +%s; }
PG18=18.7-202612070809-minimal-trixie; D18=sha256:549fb90bb0f5ec531b2e26fb3181f94f616e57d3e9661437522f0532860672c9
render(){ $H template databases $A -n databases --kube-version 1.34.13 -f $A/values.yaml -f $A/values-test.yaml -f $A/tests/on.yaml --set backup.endpoint=https://s3.store.svc,cluster.storage.size=3Gi --set "apiServer.cidrs={$SRV/32}" "$@" | python3 "$HERE/objects.py" || die render; }
sync(){ render "$@"; k apply --server-side --force-conflicts -f own-1.yaml >/dev/null || die own-1; for i in $(seq 1 12); do k apply --server-side --force-conflicts -f own-2.yaml >/dev/null 2>apply.err && break; sleep 8; done; [ -s own-3.yaml ] && grep -q kind own-3.yaml && { k apply --server-side --force-conflicts -f own-3.yaml || die own-3; }; return 0; }
prune(){ k delete cluster/pg-restore job/$(k get job -o name | grep restore-check | cut -d/ -f2) cm/pg-restore-check netpol/pg-restore netpol/pg-restore-check --wait=true >/dev/null 2>&1; k wait --for=delete pod -l cnpg.io/cluster=pg-restore --timeout=90s >/dev/null 2>&1; }
drill(){ # name wanted; waits for the Job, prints its log
 j=$(k get job -o name | grep restore-check); for i in $(seq 1 200); do s=$(k get $j -o jsonpath='{.status.succeeded}/{.status.failed}'); [ "$s" != / ] && break; sleep 3; done
 echo "-- $1: Job succeeded/failed = $s"; k logs $j | cut -c1-200; case "$2$s" in ok1/*|bad/1) ;; *) k logs -l cnpg.io/cluster=pg-restore --all-containers --tail=30 | grep -iE 'error|fatal' | tail -5 | cut -c1-400; die "drill $1";; esac; }
date; free -m | sed -n 2p; make_tls 2>/dev/null; store_up; sleep 6; py mk backups-pg-rehearsal | grep -q '^bucket' || die "no bucket"
k3d cluster create dbspike --network dbspike-net --image rancher/k3s:v1.34.13-k3s1 --no-lb --k3s-arg '--kubelet-arg=eviction-hard=imagefs.available<1%,nodefs.available<1%@all' --k3s-arg '--kubelet-arg=eviction-minimum-reclaim=imagefs.available=1%,nodefs.available=1%@all' --k3s-arg '--disable=traefik@server:0' --k3s-arg '--disable=servicelb@server:0' --kubeconfig-update-default=false --kubeconfig-switch-context=false --timeout 180s >/dev/null 2>&1 || die "no cluster"
k3d kubeconfig get dbspike > $KUBECONFIG; chmod 600 $KUBECONFIG
kubectl create ns databases; kubectl label ns databases pod-security.kubernetes.io/enforce=restricted; kubectl create ns store
cat <<Y | kubectl apply -f -
apiVersion: v1
kind: Service
metadata: {name: s3, namespace: store}
spec: {ports: [{name: s3, port: 443, targetPort: 443}]}
---
apiVersion: discovery.k8s.io/v1
kind: EndpointSlice
metadata: {name: s3-1, namespace: store, labels: {kubernetes.io/service-name: s3}}
addressType: IPv4
ports: [{name: s3, port: 443, protocol: TCP}]
endpoints: [{addresses: ["10.231.7.250"]}]
Y
k create secret generic s3 --from-file=id=tls/id.raw --from-file=secret=tls/secret.raw --from-file=ca.crt=tls/ca.crt
k create secret generic backup-s3 --from-file=id=tls/id.raw --from-file=secret=tls/secret.raw --from-file=sse-key=c/s/sse-key
SRV=$(kubectl get node k3d-dbspike-server-0 -o jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}'); [ -n "$SRV" ] || die 'server address'
for p in server client; do k create secret tls barman-cloud-$p-tls --cert tls/barman-$p.crt --key tls/barman-$p.key; done
for l in core gateway users; do k create secret generic $l-login --type=kubernetes.io/basic-auth --from-literal=username=$l --from-literal=password=$(openssl rand -hex 16); done
log "== A. PostgreSQL 18, values-test, one node"; V18="--set cluster.image.tag=$PG18,cluster.image.digest=$D18"
render $V18; kubectl apply --server-side --force-conflicts -f own-0.yaml | tail -1; k apply --server-side -f own-1.yaml | tail -1; k rollout status deploy --timeout=300s | tail -2; [ ${PIPESTATUS[0]} = 0 ] || die 'operator or plugin'; room
sync $V18; ready pg 420s || die 'cluster pg'
base(){ sleep 20
 # Open question: the first run waited 4.5 minutes here. Is it the spread checkpoint?
 [ $1 = 1 ] && { echo "before a forced checkpoint: $(k get backup --no-headers)"; psqlp pg postgres -c "select backend_type, wait_event_type, wait_event, left(query,90) from pg_stat_activity where wait_event ~* 'checkpoint|backup'"; k logs pg-1 -c plugin-barman-cloud --tail=200 | grep -iE "error|fail" | tail -4 | cut -c1-300; }
 psqlp pg postgres -c checkpoint >/dev/null; for i in $(seq 1 60); do k get backup | grep -q "completed" && [ "$(k get backup -o jsonpath='{range .items[*]}{.status.phase}{"\n"}{end}' | grep -c completed)" -ge $1 ] && return 0; sleep 5; done; k logs pg-1 -c plugin-barman-cloud --tail=15 | cut -c1-400; die "base backup $1"; }
base 1; for i in $(seq 1 30); do [ "$(k get database users -o jsonpath='{.status.applied}')" = true ] && break; sleep 5; done
wal(){ psqlp pg postgres -c "checkpoint" -c "select pg_switch_wal()" >/dev/null; for i in $(seq 1 60); do [ "$(psqlp pg postgres -c "select count(*) from pg_ls_archive_statusdir() where name like '%.ready'")" = 0 ] && return 0; sleep 2; done; die 'wal archive'; }
sq(){ local d=$1; shift; psqlp pg $d -c "set role $d" "$@"; }
for d in core gateway users; do sq $d -c "create table items(id bigint primary key, body text)" -c "insert into items select g, md5(g::text) from generate_series(1,20000) g"; done
sleep 2; T18=$(psqlp pg postgres -c "select to_char(clock_timestamp() at time zone 'utc','YYYY-MM-DD HH24:MI:SS')||'+00'"); sleep 3; sq users -c "insert into items values (20001,'after T18')"; wal; echo "T18=$T18"
log "== B. audit lines (S36.43)"; psqlp pg postgres -c "create role auditdrill" -c "alter role auditdrill createdb" -c "drop role auditdrill" -c "select pg_sleep(0.7)" >/dev/null
P0=$(k get secret users-login -o jsonpath='{.data.password}' | base64 -d); k create secret generic users-login --type=kubernetes.io/basic-auth --from-literal=username=users --from-literal=password=$(openssl rand -hex 16) --dry-run=client -o yaml | k apply -f - >/dev/null 2>&1; k label secret users-login cnpg.io/reload=true --overwrite >/dev/null; sleep 40
P1=$(k get secret users-login -o jsonpath='{.data.password}' | base64 -d); k logs pg-1 -c postgres > pg.log
python3 -I - "$P0" "$P1" <<'P'
import json, re, sys
rows = [json.loads(l) for l in open("pg.log") if l.startswith("{")]
m = [r["record"].get("message", "") for r in rows if isinstance(r.get("record"), dict)]
raw = open("pg.log").read()
for name, pat in (("create role", r"statement: create role auditdrill"), ("alter role", r"statement: alter role auditdrill"), ("slow", r"duration: \d+.* ms .*pg_sleep"), ("authorized", r"connection authorized"), ("password words", r"(?i)password\s+'"), ("SCRAM", r"SCRAM-SHA-256\$")):
    hit = [x for x in m if re.search(pat, x)]
    print(f"{name}: {len(hit)}", re.sub(r"(?i)(password\s+)'[^']*'", r"\1'<removed>'", hit[0])[:160] if hit else "")
print("password of the login in the log:", any(p in raw for p in sys.argv[1:]))
print("log lines:", len(m), "connection lines:", sum("connection" in x for x in m), "bytes", len(raw), "ALTER ROLE lines", sum("ALTER ROLE" in x for x in m))
P
rm -f pg.log
log "== C. upgrade in place 18 to 19 (S2.9)"; U0=$(now); sync; sleep 5
for i in $(seq 1 120); do v=$(psqlp pg postgres -c "show server_version_num" 2>/dev/null); [ "${v:0:2}" = 19 ] && break; sleep 3; done; [ "${v:0:2}" = 19 ] || die upgrade; ready pg 200s || die 'ready after upgrade'; echo "PostgreSQL answers as $v after $(( $(now) - U0 )) s"
for d in core gateway users; do echo "$d: $(psqlp pg $d -c 'select count(*), sum(length(body)) from items')"; done
wal; psqlp pg postgres -c "select archived_count, failed_count, last_archived_wal from pg_stat_archiver"
cat <<Y | k create -f - -o name
apiVersion: postgresql.cnpg.io/v1
kind: Backup
metadata: {generateName: pg-after-, namespace: databases}
spec: {cluster: {name: pg}, method: plugin, pluginConfiguration: {name: barman-cloud.cloudnative-pg.io}}
Y
base 2; k get backup
log "== D. latest state, compared (S22.1)"; t=$(now); sync --set restore.enabled=true; drill latest ok; echo "from the change to a proven copy: $(( $(now) - t )) s"; prune; room
log "== E. a chosen time (S2.8)"; sq core -c "insert into items values (30001,'before')"; sleep 2; T=$(psqlp pg postgres -c "select to_char(clock_timestamp() at time zone 'utc','YYYY-MM-DD HH24:MI:SS')||'+00'"); sleep 3; sq core -c "insert into items values (30002,'after')"; wal; sync --set restore.enabled=true,restore.compare=false --set-string "restore.targetTime=$T"; drill time ok; prune
log "== F. the same time, compared: must fail"; sync --set restore.enabled=true --set-string "restore.targetTime=$T"; drill differs bad; prune
log "== G. a time before the upgrade from the archive of 18"; sync --set restore.enabled=true,restore.compare=false,restore.image.tag=$PG18,restore.image.digest=$D18 --set-string "restore.targetTime=$T18"; drill T18 ok; prune
log "== H. a time before the first backup: must not start"; sync --set restore.enabled=true --set-string "restore.targetTime=2026-12-01 00:00:00+00"; for i in $(seq 1 40); do m=$(for p in $(k get pods -o name | grep pg-restore-1); do k logs $p --all-containers --tail=80 2>/dev/null; done | grep -oiE 'no target backup found' | head -1); [ -n "$m" ] && break; sleep 4; done; echo "message: [$m]"; k get cluster pg-restore -o jsonpath='{.status.phase}{"\n"}'; [ -n "$m" ] || die 'no clear message'; prune; sync
log "== I. two instances and back (S2.10)"; sync --set cluster.instances=2; sleep 25; echo "anti-affinity required: $(k get pods -l cnpg.io/cluster=pg --no-headers | awk '{print $1"="$3}' | tr '\n' ' ')"; t=$(now); sync --set cluster.instances=2,cluster.antiAffinity=preferred
for i in $(seq 1 80); do n=$(psqlp pg postgres -c "select count(*) from pg_stat_replication where state='streaming'" 2>/dev/null); [ "$n" = 1 ] && break; sleep 3; done; echo "streaming standbys: $n after $(( $(now) - t )) s"; [ "$n" = 1 ] || die standby; k get pods -l cnpg.io/cluster=pg; before=$(psqlp pg users -c 'select count(*) from items'); sync; for i in $(seq 1 60); do [ "$(k get pods -l cnpg.io/cluster=pg,cnpg.io/podRole=instance --no-headers | wc -l)" = 1 ] && break; sleep 3; done; ready pg 200s; k get pods,pvc -l cnpg.io/cluster=pg; echo "rows before $before, after $(psqlp pg users -c 'select count(*) from items')"
log "== J. the only pod stops (S38.6, test)"; sq users -c "create table w(id bigint primary key)"; U="kubectl -n user-service-test"; kubectl create ns user-service-test >/dev/null; $U create secret generic users-login --from-literal=password="$(k get secret users-login -o jsonpath='{.data.password}' | base64 -d)" >/dev/null
$U run writer --image=$(k get cluster pg -o jsonpath='{.spec.imageName}') --labels=vilna.io/egress-databases=true --overrides='{"spec":{"securityContext":{"runAsNonRoot":true,"runAsUser":26,"seccompProfile":{"type":"RuntimeDefault"}},"containers":[{"name":"writer","image":"'$(k get cluster pg -o jsonpath='{.spec.imageName}')'","command":["bash","-c","i=0; last=; end=$((SECONDS+120)); while [ $SECONDS -lt $end ]; do i=$((i+1)); if timeout 5 psql -XAtq \"host=pg-rw.databases.svc user=users dbname=users sslmode=require connect_timeout=3\" -c \"insert into w values($i)\" >/dev/null 2>&1; then echo ack $i; r=ok; else r=fail; fi; [ $r = \"$last\" ] || { echo \"state $(date +%s) $r\"; last=$r; }; sleep 0.2; done; echo end; sleep 600"],"securityContext":{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]}},"env":[{"name":"PGPASSWORD","valueFrom":{"secretKeyRef":{"name":"users-login","key":"password"}}}]}]}}' >/dev/null; $U wait --for=condition=Ready pod/writer --timeout=60s >/dev/null || die writer; sleep 12; X=$(now); k delete pod $(prim) --grace-period=0 --force >/dev/null 2>&1; for i in $(seq 1 50); do $U logs writer | grep -q '^end' && break; sleep 3; done
$U logs writer | grep state | awk -v x=$X '{print $3, $2-x " s after the stop"}'; $U logs writer | awk '/^ack/{print $2}' | sort > ack.txt; psqlp pg users -c "select id from w" | sort > rows.txt; echo "confirmed $(wc -l < ack.txt), missing $(comm -23 ack.txt rows.txt | wc -l)"; [ -s ack.txt ] || die 'no writes'
free -m | sed -n 2p; room; log DRILL-DONE

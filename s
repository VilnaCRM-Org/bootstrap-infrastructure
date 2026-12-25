#!/bin/sh
# Signs the certificate of the first admin of one k3s cluster (docs/kube-access.md).
#
# The owner runs it once, as root, in the Contabo rescue system of the node, where no
# login to the cluster is needed. `contabo_kube_access.py rescue` fills in the three
# marked values; its sha256 covers them too. It signs this one request and nothing else,
# prints no key and never copies the key of the CA. An argument names a folder where the
# disk of the node is mounted already; without one it finds and mounts the disk itself.
set -eu
umask 077
node='rehearsal-1'
login='Kravalg'
group='vilna:infra-admins'
server='var/lib/rancher/k3s/server'
disk="${1:-}"
mounted=''
work="$(mktemp -d)"

stop() {
  echo "STOP: $*" >&2
  exit 1
}

cleanup() {
  rm -rf "$work"
  [ -z "$mounted" ] || umount "$mounted" || echo "Run: umount $mounted" >&2
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

find_disk() {
  mkdir -p /mnt/node
  for part in $(lsblk -nrpo NAME,FSTYPE | awk '$2 == "ext4" || $2 == "xfs" {print $1}'); do
    mount -o ro "$part" /mnt/node 2>/dev/null || continue
    if [ -f "/mnt/node/$server/tls/client-ca.key" ]; then
      disk=/mnt/node
      mounted=/mnt/node
      mount -o remount,rw /mnt/node
      return
    fi
    umount /mnt/node
  done
  stop "no disk with k3s found. Mount it by hand and run: sh s <folder>"
}

[ -n "$disk" ] || find_disk
grep -qx "node-name: $node" "$disk/etc/rancher/k3s/config.yaml" ||
  stop "this is not the disk of $node. Nothing was signed."

echo "== Break-glass drill: $(date -u +%Y-%m-%dT%H:%MZ), $node: root shell, disk is readable"
journalctl -D "$disk/var/log/journal" -u vilna-host-tunnel -n 1 --no-pager 2>/dev/null ||
  echo "(the journal cannot be shown here)"

cat >"$work/csr" <<'CSR'
-----BEGIN CERTIFICATE REQUEST-----
MIHqMIGRAgEAMC8xGzAZBgNVBAoMEnZpbG5hOmluZnJhLWFkbWluczEQMA4GA1UE
AwwHS3JhdmFsZzBZMBMGByqGSM49AgEGCCqGSM49AwEHA0IABMs+WjUJPz71Djhm
BvfqGGfL2uf9S5LinBuRd4sH8BlGnvEIE2Ysg3w3t7r5tDR5RMte4E+IvZJaI4vp
L2EV5gqgADAKBggqhkjOPQQDAgNIADBFAiBGCluEbsuPMFTd2aNxC1dWq0s6uukk
+Ix53cqQRm/12QIhANG3GklWntSFbXavDNEw+3FFo+gZV+38cHoln/5mOmgK
-----END CERTIFICATE REQUEST-----
CSR
subject="$(openssl req -in "$work/csr" -noout -subject -nameopt RFC2253)"
[ "$subject" = "subject=CN=$login,O=$group" ] ||
  stop "the request names somebody else: $subject. Nothing was signed."

# Extensions of the request are not copied: only these apply.
cat >"$work/ext" <<'EXT'
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=clientAuth
EXT
tls="$disk/$server/tls"
openssl x509 -req -in "$work/csr" -days 30 -set_serial "0x$(openssl rand -hex 16)" \
  -CA "$tls/client-ca.crt" -CAkey "$tls/client-ca.key" \
  -extfile "$work/ext" -out "$work/crt" 2>/dev/null || stop "openssl could not sign."

# k3s applies this folder at the next start.
cat >"$work/binding" <<'YAML'
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: vilna-infra-admins
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: cluster-admin
subjects:
  - apiGroup: rbac.authorization.k8s.io
    kind: Group
    name: vilna:infra-admins
YAML
mkdir -p "$disk/$server/manifests" "$disk/$server/static/vilna-access"
cp "$work/binding" "$disk/$server/manifests/vilna-infra-admins.yaml"

# k3s serves this folder without a login on port 6443, which only Cloudflare Access and
# the cluster itself reach. A certificate is public; it is useless without its key.
cp "$work/crt" "$disk/$server/static/vilna-access/admin.crt"

print="$(sha256sum "$tls/server-ca.crt" | cut -c1-24)"
echo "== Signed for 30 days: $subject"
echo "== WRITE THIS DOWN, the fingerprint of the cluster:"
echo "   $(echo "$print" | sed 's/..../& /g')"
sync
if [ -n "$mounted" ]; then
  umount "$mounted" || stop "the disk is still in use. Run: cd /; umount $mounted"
  mounted=''
  echo "== The disk is unmounted. Now leave the rescue system in the Contabo panel."
else
  echo "== First run: cd /; umount $disk"
  echo "== Then leave the rescue system in the Contabo panel."
fi

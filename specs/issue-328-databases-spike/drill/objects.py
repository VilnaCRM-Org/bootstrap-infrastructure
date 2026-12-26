import sys, yaml
out = []
for d in yaml.safe_load_all(sys.stdin):
    if not d or d["kind"] == "SealedSecret": continue
    if d["kind"] == "ObjectStore": d["spec"]["configuration"]["endpointCA"] = {"name": "s3", "key": "ca.crt"}
    out.append(d)
# The only extra rule: the local store has a private address, which the chart leaves out.
out.append({"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy", "metadata": {"name": "spike-store"}, "spec": {"podSelector": {"matchExpressions": [{"key": "cnpg.io/cluster", "operator": "In", "values": ["pg", "pg-restore"]}, {"key": "cnpg.io/poolerName", "operator": "DoesNotExist"}]}, "policyTypes": ["Egress"], "egress": [{"to": [{"ipBlock": {"cidr": "10.231.7.250/32"}}], "ports": [{"port": 443, "protocol": "TCP"}]}]}})
wave = lambda d: int((d["metadata"].get("annotations") or {}).get("argocd.argoproj.io/sync-wave", 0))
crd = [d for d in out if d["kind"] == "CustomResourceDefinition"]
rest = [d for d in out if d not in crd]
for i, part in enumerate([crd, [d for d in rest if wave(d) <= 0], [d for d in rest if 0 < wave(d) < 5], [d for d in rest if wave(d) == 5]]):
    yaml.safe_dump_all(sorted(part, key=wave), open(f"own-{i}.yaml", "w"))

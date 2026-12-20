# Research

Sources: issues #385 and #390; `specs/issue-307-k8s-native-platform/epics.md`
(S1.4, S1.9); `prd.md` FR-5, FR-38; PR #794 (branch
`claude/389-k3s-cloud-init-4d0901`) and PR #793 (branch
`claude/384-contabo-network-bd91d4`).

Facts the design depends on:

1. #794 reads these environment secrets in the `reinstall-run` job only:
   `K3S_CLUSTER_TOKEN`, `K3S_ETCD_S3_ACCESS_KEY_ID`,
   `K3S_ETCD_S3_SECRET_ACCESS_KEY` (every node), `K3S_SEALING_CERT_PEM`,
   `K3S_SEALING_KEY_PEM`, `ARGOCD_GITHUB_APP_ID`,
   `ARGOCD_GITHUB_APP_INSTALLATION_ID`, `ARGOCD_GITHUB_APP_PRIVATE_KEY` (init
   node), `CONTABO_WG_PRIVATE_KEY_<NODE>`.
2. #794 docs: `CONTABO_WG_PRIVATE_KEY_MAIN_1..3` only in `contabo-prod`,
   `CONTABO_WG_PRIVATE_KEY_REHEARSAL_1` only in `contabo-test`; every value
   differs per environment; no repository-level or organization-level secret
   may use a bootstrap name (RI008 refuses a foreign WireGuard key).
3. Stack mapping: environment `prod` uses `pulumi/clusters/Pulumi.main.yaml`
   (main-1..3); environment `test` uses `Pulumi.rehearsal.yaml` (rehearsal-1).
4. `sealingKeyFingerprint` = lowercase hex SHA-256 of the sealing
   certificate's DER bytes (`certificate_fingerprint` in
   `scripts/k3s_first_boot.py` of #794).
5. #793: WireGuard keys are canonical base64 of 32 bytes
   (`_wireguard_key` in `scripts/contabo_node_network.py`); stack file field
   `wireguardPublicKey` per node.
6. `cryptography==50.0.1` is already a runtime dependency (X25519, RSA,
   X.509, PKCS8 encryption).
7. Existing organization secrets from #749 (state backend):
   `CONTABO_CLIENT_ID`, `CONTABO_CLIENT_SECRET`, `CONTABO_API_USER`,
   `CONTABO_API_PASSWORD`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`,
   `PULUMI_CONFIG_PASSPHRASE`; variable `R2_ACCOUNT_ID`.
8. `gh secret set NAME --env E --repo R` reads the value from stdin when no
   `--body` is given, so the value never enters argv or the terminal.
9. Sealed Secrets accepts a bring-your-own key as a `kubernetes.io/tls`
   Secret labelled `sealedsecrets.bitnami.com/sealed-secrets-key=active`;
   the controller default key is RSA 4096 with a self-signed certificate.

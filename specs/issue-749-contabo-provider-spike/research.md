# Research: S38.1 Contabo provider spike (issue 749)

Source of truth: `specs/issue-307-k8s-native-platform/` (epic E38, FR-104, R58, R59, ADR-41, ADR-46).
Issue: VilnaCRM-Org/bootstrap-infrastructure#749. Planning date of this slice: 2026-12-17.

## Facts checked on 2026-12-17

| Fact | Value | Source |
| --- | --- | --- |
| Latest provider version | `contabo/contabo` 0.1.44, published 2026-07-16 (the planning pin is still the latest) | registry.terraform.io |
| Pulumi route | Terraform bridge through a parameterized package: `packages:` in `Pulumi.yaml` with `source: terraform-provider` and the exact version | Pulumi 3.223 CLI |
| Provider credentials | env `CNTB_OAUTH2_CLIENT_ID`, `CNTB_OAUTH2_CLIENT_SECRET`, `CNTB_OAUTH2_USER`, `CNTB_OAUTH2_PASS` | provider guide |
| Reinstall warning | The `contabo_instance` docs say that changing `image_id`, `user_data`, `root_password` or `ssh_keys` reinstalls the server | provider docs |
| Firewall schema | `contabo_firewall.rules.inbound[].src_cidr.ipv4/ipv6` are optional sets | provider docs |
| Benchmark node | One Cloud VPS 8 NVMe exists at 212.90.121.155; it is shared and out of scope | session brief |
| Server price | 12.70 euro net a month per Cloud VPS 8 NVMe in the EU; 20 percent VAT | `research.md` of the org bundle |

## The five problems under test

1. P1 empty firewall source CIDR: the provider is reported to panic.
2. P2 `product_id` change: reported as silently ignored.
3. P3 destroy: reported to return HTTP 422 for a non-cancellable instance.
4. P4 `user_data` / `image_id` change: reported to reinstall the server, so `ignoreChanges` is needed.
5. P5 cancellation: cannot be reversed; cloud-init works on Contabo default images only.

Each is reproduced or ruled out by a live run (T38.1.1) and has a guard or a manual step.

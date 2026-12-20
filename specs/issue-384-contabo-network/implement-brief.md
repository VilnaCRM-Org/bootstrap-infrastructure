# Implement brief: S1.3 (#384), attempt 1

Worktree: `/home/kravtsov/Documents/VilnaCRM/bootstrap-infrastructure/.claude/worktrees/384-contabo-network-bd91d4`
(branch `claude/384-contabo-network-bd91d4`). Read `prd.md` and
`architecture.md` in this directory first; they are the contract.
Repository rules: `AGENTS.md` (100 % coverage, `uv run`, no secrets, no live
Pulumi apply, no new bash helper scripts).

## Work items

1. `pulumi/clusters/network.py` (new). Pure Python 3 stdlib only (plus
   `yaml` only if already a dependency; prefer `json`-free plain dict output).
   No `pulumi` or `pulumi_contabo` import. Functions and constants exactly as
   in `architecture.md`, with docstrings. Validation with `ipaddress`:
   peers must be IPv4 host addresses that are global (`is_global`), never
   `0.0.0.0/0`. Raise `ValueError` with clear messages.
   Firewall rule dict shape must stay the one the stack already uses:
   `{"protocol", "dest_ports", "src_cidr": [{"ipv4": [...]}], "action": "accept", "status": "active"}`
   inside `[{"inbound": [...]}]`.
2. `tests/unit/test_contabo_network.py` (new): import the module by adding
   `pulumi/clusters` to `sys.path` (same pattern as the scripts tests). 100 %
   line and branch coverage of `network.py`; cover every error path; assert
   the ruleset has no `flush ruleset`, no port 22, has `policy drop`, the
   delete-table prelude, the peers set; assert the cloud-init fragment paths,
   modes and that `runcmd` enables `vilna-host-firewall.service`; assert the
   systemd unit has no `ExecStop` and is ordered `Before=network-pre.target`.
3. `pulumi/clusters/__main__.py`: import `network` (the program directory is
   on `sys.path` when Pulumi runs `__main__.py`); build the firewall `rules`
   from `pulumi.Output.all(*[i.ip_configs for i in instances]).apply(...)`
   using `network.peer_ipv4` and `network.firewall_rules`; add
   `instance_ids` only when `config.get_bool("firewallAttach")` is true
   (default false), from `network.firewall_instance_ids`. Keep the resource
   name, `protect`, `retain_on_delete`. Update the module docstring. Export
   `peerIpv4` as a stack output.
4. `Pulumi.main.yaml`, `Pulumi.rehearsal.yaml`: remove
   `firewallSourceIpv4`; add `contabo-clusters:firewallAttach: false` with a
   comment that attaching waits for the Cloudflare Access host tunnel
   (S38.3) and that the Contabo VNC console is break-glass.
5. `scripts/contabo_preapply_guard.py` and `scripts/contabo_stack.py`:
   remove the `firewallSourceIpv4` requirement (`FIREWALL_KEY`,
   `source_ipv4`, `_parse_ipv4`, `firewall_spec`). Replace the static
   `firewall --stack-config` check with a check that `firewallAttach`, when
   present, is a boolean (keep the CLI flag so the workflow line
   `firewall --stack-config` keeps working). Extend `check_inbound_rule` so a
   rule is refused when its protocol is not `tcp`/`udp`, or when any
   `dest_ports` entry is outside `{6443, 2379, 2380, 10250}` for `tcp` or
   `{51820}` for `udp`, or when `dest_ports` is missing or empty (an empty
   list means all ports). Accept both spellings `dest_ports`/`destPorts`.
   Update `run_checks` in `contabo_stack.py` accordingly. Do not weaken any
   other check.
6. Update the affected tests in `tests/unit/test_contabo_preapply_guard.py`
   and `tests/unit/test_contabo_stack.py`, and the workflow contract test only
   if needed. Keep 100 % coverage of `scripts/*`.
7. `docs/contabo-provider.md`: add a section "Network policy (S1.3, issue
   384)" with the port table, the two layers, the admin path (Cloudflare
   Access over the host tunnel, S38.3) and break-glass (Contabo VNC console),
   the lockout analysis from `architecture.md`, and how S1.8 consumes
   `network.cloud_init_fragment`. Update row P1 of the provider-facts table
   (it mentions `firewallSourceIpv4`).

## Validation (run, report exact results)

- `uv run pytest -q tests/unit/test_contabo_network.py tests/unit/test_contabo_preapply_guard.py tests/unit/test_contabo_stack.py tests/unit/test_contabo_workflow_contract.py --cov=./pulumi --cov=./scripts --cov-branch --cov-report=term-missing` (max 4 workers; no xdist needed)
- `uv run ruff check pulumi scripts tests` and `uv run ruff format --check pulumi scripts tests`
- `uv run python scripts/contabo_preapply_guard.py firewall --stack-config pulumi/clusters/Pulumi.main.yaml` and the same for rehearsal
- `make test-unit` if Docker is available (run in background); otherwise say so.

Do not commit or push; the coordinator commits. Do not run any `pulumi`
command against a real backend.

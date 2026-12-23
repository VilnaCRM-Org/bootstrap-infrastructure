"""Drift and idempotence helpers for the Contabo cluster stacks (issues 707, 770).

Pure file-in, file-out logic for ``contabo-drift.yml`` and the idempotence job
of ``contabo-pulumi.yml``. Nothing here reads a credential, calls Contabo or
Pulumi, or prints a property value: reports hold resource identifiers and
property *names* only.

Subcommands (exit 0 clean, 1 findings, 2 refused input):

* ``matrix`` prints the nightly job matrix built from
  ``contabo_stack.ENVIRONMENT_STACKS``, the one environment-to-stack map.
* ``analyse`` turns ``pulumi preview --refresh --json`` output into a report.
  A URN is drift when its refresh step's ``oldState`` differs from the
  ``oldState`` of its next step (inputs and outputs) or a ``create`` follows
  the refresh; any other non-``same`` step is pending. ``--preview`` and
  ``--pulumi-status`` repeat in pairs: the nightly analyses its R2 pass and
  its Cloudflare edge pass as one report.
* ``refresh-excludes`` prints the edge URN patterns the R2 pass excludes, and
  ``edge-targets`` prints the same patterns, which the edge pass targets.
* ``issue-body`` renders a report (or a gap finding) as escaped Markdown.
* ``gap`` checks the previous scheduled run of the nightly workflow.
* ``prod-block`` refuses a prod ``up`` while a test-drift issue is open.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import contabo_preapply_guard as guard
import contabo_stack as stack

EXIT_OK = stack.EXIT_OK
EXIT_FINDINGS = stack.EXIT_FINDINGS
EXIT_REFUSED = stack.EXIT_REFUSED

DESCRIPTION = "Drift and idempotence helpers for the Contabo cluster stacks."

STATUS_CLEAN = "clean"
STATUS_PENDING = "pending"
STATUS_DRIFT = "drift"
STATUS_FAILED = "failed"
STATUSES = (STATUS_CLEAN, STATUS_PENDING, STATUS_DRIFT, STATUS_FAILED)
# A change is drift when a refresh step changed the URN's state (out-of-band);
# it is pending when only a plan step differs: the checked-out code and the
# state disagree, for example an applied but unmerged PR.
KIND_DRIFT = "drift"
KIND_PENDING = "pending"

OP_SAME = "same"
OP_REFRESH = "refresh"
OP_CREATE = "create"
OP_UPDATE = "update"
# Every step operation Pulumi documents; an operation outside this set is
# treated as drift (fail closed) rather than as a code-only difference.
KNOWN_OPS = frozenset(
    {
        OP_SAME,
        OP_REFRESH,
        OP_CREATE,
        OP_UPDATE,
        "delete",
        "replace",
        "create-replacement",
        "delete-replaced",
        "read",
        "read-replacement",
        "read-discard",
        "discard-replaced",
        "remove-pending-replace",
        "import",
        "import-replacement",
    }
)
UNKNOWN_OP = "unknown"
UNKNOWN_TYPE = "<unknown type>"

# Label that blocks a prod ``up`` (FR-5); the nightly workflow applies it.
TEST_DRIFT_LABEL = "contabo-drift-test"
# Scheduled-run conclusions that mean the check did not really run (FR-7).
# ``timed_out`` and ``failure`` are left out on purpose: the drift issue
# already covers a run that started and failed.
GAP_CONCLUSIONS = frozenset({"cancelled", "skipped", "startup_failure", "stale"})
DEFAULT_MAX_GAP_HOURS = 26.0
SECONDS_PER_HOUR = 3600
MAX_TABLE_ROWS = 200
MAX_DIAGNOSTICS = 20
# The Cloudflare edge types: Zero Trust (tunnels, tunnel configs, Access
# policies and applications), DNS records, rulesets and zone settings. The R2
# read token (CLOUDFLARE_R2_READ_TOKEN) by design never gains a Zone, DNS,
# Tunnel or Access permission (docs/r2-buckets.md), so the nightly runs two
# passes: the R2 pass excludes these types (`pulumi preview --exclude`), and
# the edge pass targets only them (`--target`) with the read-only edge token
# (CLOUDFLARE_EDGE_READ_TOKEN of the `contabo-<env>-drift` environment). The
# post-apply idempotence preview has no refresh and must not use this list.
EDGE_URNS = (
    "**cloudflare:index/zeroTrust**",
    "**cloudflare:index/dnsRecord:DnsRecord::**",
    "**cloudflare:index/ruleset:Ruleset::**",
    "**cloudflare:index/zoneSetting:ZoneSetting::**",
)
REFRESH_EXCLUDED_URNS = EDGE_URNS
# Connection-state outputs of a tunnel that Cloudflare changes on its own
# whenever a connector (re)connects or stops; comparing them would report
# drift after every reconnect. Connector health is not configuration drift.
# A deleted tunnel still shows (``deletedAt``, or a create after the refresh).
TUNNEL_TYPE = "cloudflare:index/zeroTrustTunnelCloudflared:ZeroTrustTunnelCloudflared"
VOLATILE_PROPERTIES: dict[str, frozenset[str]] = {
    TUNNEL_TYPE: frozenset(
        {"connections", "connsActiveAt", "connsInactiveAt", "status"}
    ),
}
# A Contabo firewall's ``instancesStatuses`` output is the per-node apply
# status Contabo reports once the firewall is attached (API enum ``ok``,
# ``processing``, ``deleting``, ``error_processing``, ``error_deleting``); the
# provider stores ``[]`` until its first read. A status list counts as healthy
# when every entry has exactly the known keys, status ``ok`` and no error
# message, and its instance ids are exactly the firewall's ``instanceIds``. An
# empty list is healthy in the stored (pre-refresh) state, but in the
# refreshed state only when no instance is attached. Two healthy lists compare
# equal; any other list is compared as it is, so a change to it is drift.
FIREWALL_TYPE = "contabo:index/firewall:Firewall"
FIREWALL_STATUSES = "instancesStatuses"
FIREWALL_STATUS_KEYS = frozenset({"instanceId", "status", "errorMessage"})
FIREWALL_STATUS_HEALTHY = "ok"
# Contabo reads back its own default inbound rule ("Block all traffic": drop,
# any protocol, any port, any source) after the rules a firewall was given;
# its panel states that all inbound traffic is blocked by default. A live
# ``rules`` list is compared without exactly one such trailing rule, so the
# reviewed rules plus that rule equal the reviewed rules. Any other extra,
# missing, reordered or changed rule is still drift. The port and source
# lists are sets in the provider schema, so they compare sorted. Every source
# entry carries both address families as explicit lists: the provider always
# sends both (an unset one as ``[]``) and stores both as sets, so a missing
# family is filled in as ``[]`` and any other value (``None``, a non-empty
# list) is compared as it is.
FIREWALL_RULES = "rules"
FIREWALL_INBOUNDS = "inbounds"
FIREWALL_SET_KEYS = ("destPorts",)
FIREWALL_CIDR_KEYS = ("ipv4s", "ipv6s")
FIREWALL_DEFAULT_RULE: dict[str, Any] = {
    "action": "drop",
    "protocol": "",
    "destPorts": [],
    "srcCidrs": [{"ipv4s": [], "ipv6s": []}],
    "status": "active",
}
FIREWALL_DEFAULT_RULE_NAME = "Block all traffic"
# The default-rule equivalence is the nightly's policy only (``analyse
# --nightly-equivalence``): the post-apply idempotence check promises zero
# planned operations and never passes the flag. Even then an update counts as
# the default rule only when this preview's refresh read the rule from
# Contabo (the stored rules lack it, the refreshed ones end with it), and its
# non-zero exit counts as explained only when it is provably the
# ``--expect-no-changes`` assertion: a complete preview (``changeSummary``
# and ``duration``) with no error diagnostic, whose stderr holds that one
# message and nothing else.
EXPECT_NO_CHANGES_LINE = re.compile(
    r"(?:error: )+no changes were expected but changes were proposed"
)
ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")
_HEALTHY = object()
# The bridged Terraform providers keep ``__pulumi_raw_state_delta``, the shape
# of each output as raw Terraform state (array lengths, renamed keys). It is
# bookkeeping derived from the outputs, so the entries (``obj.ps.<name>`` and
# ``obj.renamed.<name>``) of a volatile property, and of a normalised property
# whose normalised values are equal, are left out; every other entry of the
# delta is still compared.
RAW_STATE_DELTA = "__pulumi_raw_state_delta"
RAW_DELTA_SECTIONS = ("ps", "renamed")
# Properties Cloudflare reads back in another letter case than the program
# sets: the program sets the R2 location hint ``weur``, the API reports
# locations in upper case, and the provider plans no change for it. Only a
# case difference is ignored; any other location difference is still drift.
R2_BUCKET_TYPE = "cloudflare:index/r2Bucket:R2Bucket"
CASE_INSENSITIVE_PROPERTIES: dict[str, frozenset[str]] = {
    R2_BUCKET_TYPE: frozenset({"location"}),
}
# The edge token reaches the edge pass as CLOUDFLARE_API_TOKEN; this name holds
# it in the analysis step only, so its value is scrubbed from the log too.
EDGE_READ_ENV = "CLOUDFLARE_EDGE_READ_TOKEN"
SCRUB_ENV = (*stack.PREVIEW_SCRUB_ENV, EDGE_READ_ENV)
MAX_DIAGNOSTIC_CHARS = 500
SEVERITY_ERROR = "error"

_ABSENT = object()


class DriftError(ValueError):
    """Raised when an input is missing or malformed."""


# ------------------------------------------------------------------------ matrix


def build_matrix() -> dict[str, list[dict[str, str]]]:
    """Return the job matrix of the scope map, one leg per environment."""
    return {
        "include": [
            {"environment": environment, "stack": stack_name}
            for environment, stack_name in stack.ENVIRONMENT_STACKS.items()
        ]
    }


# ----------------------------------------------------------------------- analyse


def _section(state: object, name: str) -> Mapping[str, Any]:
    """Return the ``inputs`` or ``outputs`` mapping of a state, or empty."""
    if isinstance(state, Mapping):
        value = cast("Mapping[str, Any]", state).get(name)
        if isinstance(value, Mapping):
            return cast("Mapping[str, Any]", value)
    return {}


def _raw_delta_without(delta: object, names: frozenset[str]) -> object:
    """Return a raw state delta without the ``ps``/``renamed`` entries of names.

    Any other shape is returned unchanged, so it is still compared whole.
    """
    if not names or not isinstance(delta, Mapping):
        return delta
    obj = cast("Mapping[str, Any]", delta).get("obj")
    if not isinstance(obj, Mapping):
        return delta
    pruned = dict(cast("Mapping[str, Any]", obj))
    for section in RAW_DELTA_SECTIONS:
        entries = pruned.get(section)
        if not isinstance(entries, Mapping):
            continue
        kept = {
            key: value
            for key, value in cast("Mapping[str, Any]", entries).items()
            if key not in names
        }
        if kept:
            pruned[section] = kept
        else:
            del pruned[section]
    return {**cast("Mapping[str, Any]", delta), "obj": pruned}


def _healthy_entry(entry: object) -> bool:
    """Return True for one active, error-free status entry of known shape."""
    if not isinstance(entry, Mapping):
        return False
    status = cast("Mapping[str, Any]", entry)
    return (
        set(status) == FIREWALL_STATUS_KEYS
        and status["status"] == FIREWALL_STATUS_HEALTHY
        and status["errorMessage"] in ("", None)
    )


def _firewall_statuses(
    value: object, section: Mapping[str, Any], stored: bool
) -> object:
    """Return ``_HEALTHY`` for a healthy firewall status list, else the value.

    ``stored`` is True for the pre-refresh state, where the provider keeps
    ``[]`` until it first reads the firewall.
    """
    if not isinstance(value, list):
        return value
    ids = section.get("instanceIds")
    if not value:
        return _HEALTHY if stored or not ids else value
    return _HEALTHY if _statuses_cover(value, ids) else value


def _statuses_cover(statuses: list[Any], ids: object) -> bool:
    """Return True when healthy entries report exactly the attached ids."""
    if not isinstance(ids, list) or not all(_healthy_entry(e) for e in statuses):
        return False
    reported = sorted(str(entry["instanceId"]) for entry in statuses)
    return reported == sorted(str(i) for i in ids)


def _sorted_set(value: object) -> object:
    """Return a list of strings sorted (a provider set); any other value as is."""
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return sorted(value)
    return value


def _canonical_cidr(cidr: object) -> object:
    """Return a source entry with both address families as sorted sets.

    A family the entry leaves out is an explicit ``[]``; a present value is
    kept (sorted when it is a list of strings), so ``None`` or any address
    still differs from ``[]``.
    """
    if not isinstance(cidr, Mapping):
        return cidr
    entry = {key: [] for key in FIREWALL_CIDR_KEYS}
    entry.update(cast("Mapping[str, Any]", cidr))
    return {
        key: _sorted_set(value) if key in FIREWALL_CIDR_KEYS else value
        for key, value in entry.items()
    }


def _canonical_rule(rule: object) -> object:
    """Return an inbound rule with its port and source sets in sorted order."""
    if not isinstance(rule, Mapping):
        return rule
    canonical = {
        key: _sorted_set(value) if key in FIREWALL_SET_KEYS else value
        for key, value in cast("Mapping[str, Any]", rule).items()
    }
    sources = canonical.get("srcCidrs")
    if isinstance(sources, list):
        canonical["srcCidrs"] = [_canonical_cidr(cidr) for cidr in sources]
    return canonical


def _is_default_rule(rule: object) -> bool:
    """Return True for Contabo's own default rule in its canonical form."""
    if not isinstance(rule, Mapping):
        return False
    fields = dict(cast("Mapping[str, Any]", rule))
    if fields.pop("displayName", FIREWALL_DEFAULT_RULE_NAME) != (
        FIREWALL_DEFAULT_RULE_NAME
    ):
        return False
    return fields == FIREWALL_DEFAULT_RULE


def _ends_with_default_rule(rules: object) -> bool:
    """Return True when rules hold one group ending with the default rule."""
    if not isinstance(rules, list) or len(rules) != 1:
        return False
    group = rules[0]
    inbounds = group.get(FIREWALL_INBOUNDS) if isinstance(group, Mapping) else None
    if not isinstance(inbounds, list) or not inbounds:
        return False
    return _is_default_rule(_canonical_rule(inbounds[-1]))


def _firewall_rules(value: object, live: bool) -> object:
    """Return firewall rules in canonical form; an unknown shape as is.

    ``live`` is True for rules read from the live firewall: exactly one
    trailing Contabo default rule is then left out.
    """
    if not isinstance(value, list):
        return value
    groups = []
    for group in value:
        inbounds = group.get(FIREWALL_INBOUNDS) if isinstance(group, Mapping) else None
        if not isinstance(inbounds, list):
            return value
        rules = [_canonical_rule(rule) for rule in inbounds]
        groups.append({**group, FIREWALL_INBOUNDS: rules})
    if live and len(groups) == 1:
        rules = groups[0][FIREWALL_INBOUNDS]
        if rules and _is_default_rule(rules[-1]):
            groups[0] = {**groups[0], FIREWALL_INBOUNDS: rules[:-1]}
    return groups


def _comparable(
    key: str,
    value: object,
    type_token: object,
    section: Mapping[str, Any],
    stored: bool,
) -> object:
    """Return the value of one property as the drift comparison sees it."""
    if type_token == FIREWALL_TYPE and key == FIREWALL_STATUSES:
        return _firewall_statuses(value, section, stored)
    if type_token == FIREWALL_TYPE and key == FIREWALL_RULES:
        return _firewall_rules(value, live=not stored)
    if (
        isinstance(type_token, str)
        and key in CASE_INSENSITIVE_PROPERTIES.get(type_token, frozenset())
        and isinstance(value, str)
    ):
        return value.casefold()
    return value


def _section_diff(
    before: Mapping[str, Any], after: Mapping[str, Any], type_token: object
) -> set[str]:
    """Return the names that differ in one section, before any is ignored."""
    was = {
        str(k): _comparable(str(k), v, type_token, before, True)
        for k, v in before.items()
    }
    now = {
        str(k): _comparable(str(k), v, type_token, after, False)
        for k, v in after.items()
    }
    _keep_declared_default(before, after, now, type_token)
    quiet = _quiet_names(was, now, type_token)
    for state in (was, now):
        if RAW_STATE_DELTA in state:
            state[RAW_STATE_DELTA] = _raw_delta_without(state[RAW_STATE_DELTA], quiet)
    # A value equal before normalising is never a change (a refresh step
    # repeats the stored state as its own new state).
    return {
        key
        for key in was.keys() | now.keys()
        if before.get(key, _ABSENT) != after.get(key, _ABSENT)
        and was.get(key, _ABSENT) != now.get(key, _ABSENT)
    }


def _keep_declared_default(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    now: dict[str, Any],
    type_token: object,
) -> None:
    """Compare the live firewall rules in full when the stored ones end in a default.

    A trailing live default rule is then not Contabo's addition, so nothing
    is left out of ``now``.
    """
    if (
        type_token == FIREWALL_TYPE
        and FIREWALL_RULES in after
        and _ends_with_default_rule(before.get(FIREWALL_RULES))
    ):
        now[FIREWALL_RULES] = _firewall_rules(after[FIREWALL_RULES], live=False)


def _quiet_names(
    was: Mapping[str, Any], now: Mapping[str, Any], type_token: object
) -> frozenset[str]:
    """Return the names whose raw-delta entries are left out of a comparison.

    Always those of a volatile property, and the firewall status and rules
    entries only while their normalised values are equal.
    """
    quiet: set[str] = set()
    if isinstance(type_token, str):
        quiet |= VOLATILE_PROPERTIES.get(type_token, frozenset())
    if type_token == FIREWALL_TYPE:
        quiet |= {
            name
            for name in (FIREWALL_STATUSES, FIREWALL_RULES)
            if name in was and was[name] == now.get(name, _ABSENT)
        }
    return frozenset(quiet)


def state_diff(old: object, new: object, type_token: object) -> list[str]:
    """Return the top-level names whose inputs or outputs differ between states.

    Only the ``inputs`` and ``outputs`` sections are compared (timestamps and
    source positions differ between runs). The reinstall properties of a
    contabo Instance are skipped: the program ignores them and a reinstall
    changes them, so a difference is not drift. So are the connection-state
    properties of a Cloudflare tunnel (``VOLATILE_PROPERTIES``). A Contabo
    firewall's healthy status lists compare equal (``_firewall_statuses``), an
    R2 location compares without letter case, and the raw state delta drops
    the entries of the properties found equal that way.
    """
    ignored: set[str] = set()
    if guard.is_contabo_type(type_token, "Instance"):
        ignored = set(guard.IGNORED_PROPERTIES)
    if isinstance(type_token, str):
        ignored |= VOLATILE_PROPERTIES.get(type_token, frozenset())
    names: set[str] = set()
    for section in ("inputs", "outputs"):
        changed = _section_diff(
            _section(old, section), _section(new, section), type_token
        )
        names |= changed - ignored
    return sorted(names)


def _step_op(step: Mapping[str, Any]) -> str:
    """Return the operation of a preview step as text."""
    op = step.get("op")
    return op if isinstance(op, str) and op else UNKNOWN_OP


def _refresh_findings(
    step: Mapping[str, Any], following: Mapping[str, Any] | None
) -> tuple[list[str], bool]:
    """Return the changed names of a refresh step and whether the URN vanished.

    Real Pulumi output repeats the pre-refresh state in both ``oldState`` and
    ``newState`` of a refresh step; the refreshed state is the ``oldState``
    of the URN's next non-refresh step, so that is the one compared. The
    refresh step's own old and new states are kept as a harmless fallback.
    """
    type_token = guard.step_state(step).get("type")
    names = set(state_diff(step.get("oldState"), step.get("newState"), type_token))
    vanished = False
    if following is not None:
        if following.get("op") == OP_CREATE:
            vanished = True
        elif isinstance(following.get("oldState"), Mapping):
            names |= set(
                state_diff(step.get("oldState"), following["oldState"], type_token)
            )
    return sorted(names), vanished


def step_change(
    step: Mapping[str, Any], following: Mapping[str, Any] | None = None
) -> dict[str, Any] | None:
    """Return the change record of one preview step, or None for no change.

    ``following`` is the next non-refresh step of the same URN, if any.
    """
    op = _step_op(step)
    if op == OP_SAME:
        return None
    kind = KIND_PENDING if op in KNOWN_OPS else KIND_DRIFT
    if op == OP_REFRESH:
        properties, vanished = _refresh_findings(step, following)
        old_present = isinstance(step.get("oldState"), Mapping)
        new_present = isinstance(step.get("newState"), Mapping)
        if not properties and not vanished and old_present == new_present:
            return None
        kind = KIND_DRIFT
    else:
        properties = sorted(guard.changed_properties(step))
    return {
        "urn": guard.step_urn(step),
        "type": str(guard.step_state(step).get("type") or UNKNOWN_TYPE),
        "op": op,
        "kind": kind,
        "properties": properties,
    }


def default_rule_update(
    step: Mapping[str, Any], stored: Mapping[str, Any] | None
) -> bool:
    """Return True for a firewall update planned only for the default rule.

    After a refresh the provider plans to replace the live ``rules`` (the
    oldState outputs, read from Contabo) with the program's (the newState
    inputs). ``stored`` is the URN's state before that refresh (the refresh
    step's oldState). The update is refresh noise only when it changes nothing
    but ``rules``, the refresh produced the trailing default rule (the stored
    and program rules do not end with it, the live ones do), and the live
    rules without it equal the program's.
    """
    if _step_op(step) != OP_UPDATE or guard.changed_properties(step) != {
        FIREWALL_RULES
    }:
        return False
    if guard.step_state(step).get("type") != FIREWALL_TYPE or stored is None:
        return False
    live = _section(step.get("oldState"), "outputs").get(FIREWALL_RULES)
    desired = _section(step.get("newState"), "inputs").get(FIREWALL_RULES)
    before = _section(stored, "outputs").get(FIREWALL_RULES)
    if not all(isinstance(rules, list) for rules in (live, desired, before)):
        return False
    if not _ends_with_default_rule(live) or any(
        _ends_with_default_rule(rules) for rules in (before, desired)
    ):
        return False
    return _firewall_rules(live, live=True) == _firewall_rules(desired, live=False)


def default_rule_updates(document: object) -> list[Mapping[str, Any]]:
    """Return the default-rule updates of a preview, each after its refresh."""
    stored: dict[str, Mapping[str, Any]] = {}
    found = []
    for step in guard.preview_steps(document):
        urn = guard.step_urn(step)
        if _step_op(step) == OP_REFRESH:
            old = step.get("oldState")
            if isinstance(old, Mapping):
                stored.setdefault(urn, cast("Mapping[str, Any]", old))
        elif default_rule_update(step, stored.get(urn)):
            found.append(step)
    return found


def _mark_drifted(changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Mark every change of a drifted URN as drift; return them sorted."""
    drifted = {c["urn"] for c in changes if c["kind"] == KIND_DRIFT}
    for change in changes:
        if change["urn"] in drifted:
            change["kind"] = KIND_DRIFT
    return sorted(changes, key=lambda item: (item["urn"], item["op"], item["type"]))


def collect_changes(document: object, nightly: bool = False) -> list[dict[str, Any]]:
    """Return the sorted change records of a ``pulumi preview --json`` document.

    With ``nightly`` the default-rule updates (``default_rule_updates``) are
    left out; without it every step counts (the idempotence check).
    """
    steps = guard.preview_steps(document)
    skipped = [id(step) for step in default_rule_updates(document)] if nightly else []
    following: dict[str, Mapping[str, Any]] = {}
    for step in steps:
        if _step_op(step) != OP_REFRESH:
            following.setdefault(guard.step_urn(step), step)
    changes = [
        change
        for change in (
            step_change(step, following.get(guard.step_urn(step)))
            for step in steps
            if id(step) not in skipped
        )
        if change is not None
    ]
    return _mark_drifted(changes)


def _diagnostics(document: object) -> list[Mapping[str, Any]]:
    """Return the error-severity diagnostics of a preview document, if any."""
    if not isinstance(document, Mapping):
        return []
    items = cast("Mapping[str, Any]", document).get("diagnostics")
    if not isinstance(items, list):
        return []
    return [
        cast("Mapping[str, Any]", item)
        for item in items
        if isinstance(item, Mapping) and item.get("severity") == SEVERITY_ERROR
    ]


def _status(changes: Sequence[Mapping[str, Any]], failed: bool) -> str:
    """Return the report status; failed beats drift beats pending beats clean."""
    if failed:
        return STATUS_FAILED
    if any(change["kind"] == KIND_DRIFT for change in changes):
        return STATUS_DRIFT
    return STATUS_PENDING if changes else STATUS_CLEAN


def _complete_preview(document: object) -> bool:
    """Return True for a preview document Pulumi finished writing."""
    if not isinstance(document, Mapping):
        return False
    preview = cast("Mapping[str, Any]", document)
    duration = preview.get("duration")
    return (
        isinstance(preview.get("changeSummary"), Mapping)
        and isinstance(duration, int)
        and not isinstance(duration, bool)
    )


def expected_no_changes_exit(document: object, stderr: str | None) -> bool:
    """Return True when a preview's non-zero exit is ``--expect-no-changes``.

    The preview must be complete (a ``changeSummary`` mapping and a numeric
    ``duration``) and its stderr must hold the expect-no-changes message and
    no other non-blank line. Anything else, including a missing stderr, is
    an unsuccessful preview.
    """
    if stderr is None or not _complete_preview(document):
        return False
    lines = [ANSI_ESCAPE.sub("", line).strip() for line in stderr.splitlines()]
    lines = [line for line in lines if line]
    return bool(lines) and all(EXPECT_NO_CHANGES_LINE.fullmatch(x) for x in lines)


def _part_findings(
    document: object | None,
    pulumi_status: int,
    nightly: bool = False,
    stderr: str | None = None,
) -> tuple[list[dict[str, Any]], list[Mapping[str, Any]], bool]:
    """Return the changes, error diagnostics and failed flag of one preview."""
    try:
        changes = [] if document is None else collect_changes(document, nightly)
        noise = (
            nightly and document is not None and bool(default_rule_updates(document))
        )
        readable = document is not None
    except ValueError:
        changes, noise, readable = [], False, False
    errors = _diagnostics(document)
    # Failed whenever the check is incomplete: an unreadable preview, any
    # error diagnostic, or a bad exit that no change explains. A nightly
    # default-rule update explains only the proven ``--expect-no-changes``
    # exit. The changes found stay in the report.
    explained = noise and expected_no_changes_exit(document, stderr)
    unexplained = not changes and not explained and pulumi_status != 0
    failed = not readable or bool(errors) or unexplained
    return changes, errors, failed


def build_report(
    environment: str,
    parts: Sequence[tuple[object | None, int]],
    nightly: bool = False,
    stderrs: Sequence[str | None] | None = None,
) -> dict[str, Any]:
    """Build one report from (preview document, Pulumi exit status) pairs.

    A document is None when its preview was unreadable. Status precedence is
    failed, then drift, then pending, then clean, over all the parts:
    ``failed`` means the check could not prove the stack matches its code,
    that is a part has no steps, carries an error diagnostic, or exited
    non-zero with no change that explains it. ``pulumi_status`` is the first
    non-zero exit status, else 0. The report keeps only the count and URNs of
    error diagnostics, never their messages. ``nightly`` and ``stderrs`` (one
    stderr text, or None, per part) apply the nightly equivalence policy.
    """
    changes: list[dict[str, Any]] = []
    errors: list[Mapping[str, Any]] = []
    failed = False
    texts = list(stderrs) if stderrs is not None else [None] * len(parts)
    for (document, pulumi_status), stderr in zip(parts, texts, strict=True):
        part_changes, part_errors, part_failed = _part_findings(
            document, pulumi_status, nightly, stderr
        )
        changes += part_changes
        errors += part_errors
        failed = failed or part_failed
    changes = _mark_drifted(changes)
    return {
        "environment": environment,
        "stack": stack.ENVIRONMENT_STACKS[environment],
        "status": _status(changes, failed),
        "changes": changes,
        "pulumi_status": next((code for _doc, code in parts if code != 0), 0),
        "diagnostics_count": len(errors),
        "diagnostics_urns": sorted({str(e["urn"]) for e in errors if e.get("urn")}),
    }


def _write_json(path: Path, document: object) -> None:
    """Write a deterministic JSON document with a trailing newline."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _change_line(change: Mapping[str, Any]) -> str:
    """Return one log line for a change; the indent keeps it off ``::`` commands."""
    names = ", ".join(stack.escape_markdown(name) for name in change["properties"])
    return (
        f"  - {stack.escape_markdown(change['urn'])} "
        f"({stack.escape_markdown(change['type'])}) "
        f"{stack.escape_markdown(change['kind'])} "
        f"{stack.escape_markdown(change['op'])}" + (f": {names}" if names else "")
    )


def _diagnostic_line(diagnostic: Mapping[str, Any]) -> str:
    """Return one scrubbed, escaped, truncated log line of an error diagnostic."""
    hidden = tuple(os.environ[name] for name in SCRUB_ENV if os.environ.get(name))
    message = stack.redact_text(str(diagnostic.get("message", "")), hidden)
    return "  ! " + stack.escape_markdown(message)[:MAX_DIAGNOSTIC_CHARS]


def _read_preview(path: Path) -> object | None:
    """Return a preview document; log one that is not readable.

    An unreadable mapping is still returned, because it may carry the Pulumi
    failure diagnostics; any other unreadable input becomes None.
    """
    document: object | None = None
    try:
        document = guard.read_json(path)
        guard.preview_steps(document)
    except ValueError as error:
        print(f"contabo drift: the preview {path.name} is not readable: {error}")
        return document if isinstance(document, Mapping) else None
    return document


def _read_stderr(path: Path | None) -> str | None:
    """Return a captured Pulumi stderr; None when not given or unreadable.

    The text is only matched, never printed: it may carry provider messages.
    """
    if path is None:
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _per_preview(args: argparse.Namespace, flag: str, default: object) -> list[Any]:
    """Return one ``--pulumi-<flag>`` value per ``--preview``, or the defaults."""
    given = getattr(args, f"pulumi_{flag}") or [default] * len(args.preview)
    if len(given) != len(args.preview):
        raise DriftError(f"give one --pulumi-{flag} per --preview")
    return list(given)


def _run_analyse(args: argparse.Namespace) -> int:
    """Write the report of one or more previews and name every change in the log."""
    statuses = _per_preview(args, "status", 0)
    stderr_paths = _per_preview(args, "stderr", None)
    documents = [_read_preview(path) for path in args.preview]
    texts = [_read_stderr(path) for path in stderr_paths]
    report = build_report(
        args.environment,
        list(zip(documents, statuses)),
        nightly=args.nightly_equivalence,
        stderrs=texts,
    )
    _write_json(args.output, report)
    print(f"contabo drift: {args.environment} is {report['status']}")
    for change in report["changes"]:
        print(_change_line(change))
    diagnostics = [item for document in documents for item in _diagnostics(document)]
    for diagnostic in diagnostics[:MAX_DIAGNOSTICS]:
        print(_diagnostic_line(diagnostic))
    return EXIT_OK if report["status"] == STATUS_CLEAN else EXIT_FINDINGS


# --------------------------------------------------------------------- issue body


def _require_mapping(value: object, label: str) -> Mapping[str, Any]:
    """Return a JSON object or raise a refusal."""
    if not isinstance(value, Mapping):
        raise DriftError(f"{label} must be a JSON object")
    return cast("Mapping[str, Any]", value)


def _read_object(path: Path, label: str) -> Mapping[str, Any]:
    """Read a JSON object file or raise a refusal."""
    return _require_mapping(guard.read_json(path), label)


def _change_row(value: object) -> str:
    """Render one change record as an escaped table row."""
    change = _require_mapping(value, "a report change")
    properties = change.get("properties")
    if not isinstance(properties, list):
        raise DriftError("a report change must list its properties")
    names = ", ".join(stack.escape_markdown(name) for name in properties)
    cells = [
        stack.escape_markdown(change.get("urn", "")),
        stack.escape_markdown(change.get("type", "")),
        stack.escape_markdown(change.get("op", "")),
        stack.escape_markdown(change.get("kind", "")),
        names or "-",
    ]
    return "| " + " | ".join(cells) + " |"


def _check_run_url(run_url: str) -> str:
    """Return the escaped run URL; only an https URL is accepted."""
    if not run_url.startswith("https://"):
        raise DriftError("the run URL must start with https://")
    return stack.escape_markdown(run_url)


def _exit_status(value: object) -> str:
    """Render the Pulumi exit status; null means Pulumi never ran."""
    return "not run" if value is None else stack.escape_markdown(value)


def _status_notes(report: Mapping[str, Any], status: str) -> list[str]:
    """Return the explanatory lines of a status."""
    if status == STATUS_FAILED:
        lines = [
            "The check could not prove the stack matches its code: the preview "
            "was missing or unreadable, or Pulumi failed. "
            "See the run log.",
            "",
        ]
        if report.get("reason"):
            lines += [f"Reason: {stack.escape_markdown(report['reason'])}", ""]
        if any(
            _require_mapping(change, "a report change").get("op") == "delete"
            for change in report["changes"]
        ):
            lines += [
                "A resource of the state is not in the code of the default branch. "
                "When a pull request is applied but not merged, merge it and start "
                "Contabo Drift by hand: a clean run closes this issue. Pulumi "
                "refuses to delete a protected resource, so this check fails until "
                "then, and an open issue of test blocks a prod up. When the code "
                "was removed on purpose, the owner's state step in "
                "docs/cloudflare-access.md is needed instead.",
                "",
            ]
        return lines
    if status == STATUS_PENDING:
        return [
            "The code on the default branch differs from the state, and the "
            "refresh detected no out-of-band change. Typical causes are an "
            "applied but unmerged pull request, or a merged change not yet "
            "applied. This does not block a prod up.",
            "",
        ]
    return ["No drift."] if status == STATUS_CLEAN else []


def _changes_table(changes: Sequence[object]) -> list[str]:
    """Render the change table, capped, with a note that values are omitted."""
    if not changes:
        return []
    lines = [
        "| Resource | Type | Operation | Kind | Changed properties |",
        "| --- | --- | --- | --- | --- |",
    ]
    lines += [_change_row(change) for change in changes[:MAX_TABLE_ROWS]]
    if len(changes) > MAX_TABLE_ROWS:
        lines += ["", f"{len(changes) - MAX_TABLE_ROWS} more changes not shown."]
    return [*lines, "", "Property names only; values are never printed."]


def drift_body(report: Mapping[str, Any], run_url: str) -> str:
    """Render the issue body of a drift report; every value is escaped."""
    status = report.get("status")
    environment = report.get("environment")
    changes = report.get("changes")
    if status not in STATUSES or environment not in stack.ENVIRONMENT_STACKS:
        raise DriftError("the report has no valid status and environment")
    if not isinstance(changes, list):
        raise DriftError("the report must list its changes")
    lines = [
        f"Contabo drift check of stack {stack.escape_markdown(environment)}: "
        f"{stack.escape_markdown(status)}.",
        "",
        f"Run: {_check_run_url(run_url)}",
        f"Pulumi exit status: {_exit_status(report.get('pulumi_status'))}",
        "",
        *_status_notes(report, status),
        *_changes_table(changes),
    ]
    return "\n".join(lines) + "\n"


def gap_body(gap: Mapping[str, Any], run_url: str) -> str:
    """Render the issue body of a schedule-gap finding; every value is escaped."""
    reasons = gap.get("reasons")
    if not isinstance(reasons, list):
        raise DriftError("the gap finding must list its reasons")
    lines = [
        "The nightly Contabo drift check did not run as scheduled.",
        "",
        f"Run: {_check_run_url(run_url)}",
        "",
    ]
    lines += [f"- {stack.escape_markdown(reason)}" for reason in reasons]
    lines += [
        "",
        f"Previous scheduled run: {stack.escape_markdown(gap.get('previous_run_id'))}",
        f"Created at: {stack.escape_markdown(gap.get('previous_created_at'))}",
        f"Conclusion: {stack.escape_markdown(gap.get('previous_conclusion'))}",
    ]
    return "\n".join(lines) + "\n"


def _run_issue_body(args: argparse.Namespace) -> int:
    """Print the escaped issue body of a report or of a gap finding."""
    document = _read_object(args.report, "the report")
    render = gap_body if args.kind == "gap" else drift_body
    sys.stdout.write(render(document, args.run_url))
    return EXIT_OK


# --------------------------------------------------------------------------- gap


def parse_timestamp(value: object, label: str) -> datetime:
    """Parse a timezone-aware ISO 8601 timestamp or raise a refusal."""
    if not isinstance(value, str):
        raise DriftError(f"{label} must be an ISO 8601 timestamp")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as error:
        raise DriftError(f"{label} is not an ISO 8601 timestamp") from error
    if moment.tzinfo is None:
        raise DriftError(f"{label} must carry a timezone")
    return moment


def _workflow_runs(document: object) -> list[Mapping[str, Any]]:
    """Return the run objects of the workflow-runs API response."""
    runs = document
    if isinstance(document, Mapping):
        runs = cast("Mapping[str, Any]", document).get("workflow_runs")
    if not isinstance(runs, list) or not all(isinstance(r, Mapping) for r in runs):
        raise DriftError("the runs input must be a workflow runs list")
    return cast("list[Mapping[str, Any]]", runs)


def find_gap(
    document: object, current_run_id: str, now: datetime, max_gap_hours: float
) -> dict[str, Any]:
    """Return the gap finding for the latest scheduled run before this one.

    The age is measured from the current run's own ``created_at`` when the
    response lists it (a late start of this run is not the previous run's
    fault), otherwise from ``now``. The first scheduled run ever (no earlier
    one) is not a gap.
    """
    earlier = []
    for run in _workflow_runs(document):
        created_at = parse_timestamp(run.get("created_at"), "a run created_at")
        if str(run.get("id")) == current_run_id:
            now = created_at
        else:
            earlier.append((created_at, run))
    finding: dict[str, Any] = {
        "gap": False,
        "reasons": [],
        "previous_run_id": None,
        "previous_created_at": None,
        "previous_conclusion": None,
        "max_gap_hours": max_gap_hours,
    }
    if not earlier:
        return finding
    created, latest = max(earlier, key=lambda item: item[0])
    conclusion = latest.get("conclusion")
    age_hours = (now - created).total_seconds() / SECONDS_PER_HOUR
    finding["previous_run_id"] = latest.get("id")
    finding["previous_created_at"] = latest.get("created_at")
    finding["previous_conclusion"] = conclusion
    if conclusion in GAP_CONCLUSIONS:
        finding["reasons"].append(f"the previous scheduled run concluded {conclusion}")
    if age_hours > max_gap_hours:
        finding["reasons"].append(
            f"the previous scheduled run is {age_hours:.1f} hours old, "
            f"over the {max_gap_hours:g} hour limit"
        )
    finding["gap"] = bool(finding["reasons"])
    return finding


def _run_gap(args: argparse.Namespace) -> int:
    """Print the gap finding as JSON; exit 1 on a gap."""
    now = parse_timestamp(args.now, "--now")
    finding = find_gap(
        guard.read_json(args.runs), str(args.current_run_id), now, args.max_gap_hours
    )
    print(json.dumps(finding, sort_keys=True))
    return EXIT_FINDINGS if finding["gap"] else EXIT_OK


# --------------------------------------------------------------------- prod block


def _label_names(issue: Mapping[str, Any]) -> set[str]:
    """Return the label names of one ``gh issue list --json labels`` entry."""
    labels = issue.get("labels")
    if not isinstance(labels, list):
        raise DriftError("an issue must list its labels")
    names: set[str] = set()
    for label in labels:
        name = label.get("name") if isinstance(label, Mapping) else label
        if not isinstance(name, str):
            raise DriftError("an issue label must be a name")
        names.add(name)
    return names


def blocking_issues(document: object) -> list[int]:
    """Return the numbers of open issues that carry the test-drift label."""
    if not isinstance(document, list):
        raise DriftError("the issues input must be a JSON list")
    numbers: list[int] = []
    for value in document:
        issue = _require_mapping(value, "an issue")
        number = issue.get("number")
        state = issue.get("state")
        if not isinstance(number, int) or isinstance(number, bool):
            raise DriftError("an issue must have a number")
        if not isinstance(state, str):
            raise DriftError("an issue must have a state")
        if state.lower() == "open" and TEST_DRIFT_LABEL in _label_names(issue):
            numbers.append(number)
    return sorted(numbers)


def _run_prod_block(args: argparse.Namespace) -> int:
    """Refuse (exit 1) while any open test-drift issue exists."""
    numbers = blocking_issues(guard.read_json(args.issues))
    if not numbers:
        print(f"no open {TEST_DRIFT_LABEL} issue; prod up may continue")
        return EXIT_OK
    listed = ", ".join(f"#{number}" for number in numbers)
    print(
        f"refusing prod up: open {TEST_DRIFT_LABEL} issue(s) {listed}; fix the "
        "test drift, then a clean nightly or manual drift run closes them"
    )
    return EXIT_FINDINGS


# --------------------------------------------------------------------------- CLI


def _run_matrix(_args: argparse.Namespace) -> int:
    """Print the nightly matrix as one JSON line."""
    print(json.dumps(build_matrix()))
    return EXIT_OK


def _run_refresh_excludes(_args: argparse.Namespace) -> int:
    """Print one ``--exclude`` URN pattern per line for the nightly R2 pass."""
    print("\n".join(REFRESH_EXCLUDED_URNS))
    return EXIT_OK


def _run_edge_targets(_args: argparse.Namespace) -> int:
    """Print one ``--target`` URN pattern per line for the nightly edge pass."""
    print("\n".join(EDGE_URNS))
    return EXIT_OK


def _positive_hours(text: str) -> float:
    """Parse a positive number of hours for argparse."""
    try:
        value = float(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from error
    if not value > 0:
        raise argparse.ArgumentTypeError("the limit must be greater than zero")
    return value


def _build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser; every subcommand is file in, file out."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("matrix", help="print the nightly job matrix")
    commands.add_parser(
        "refresh-excludes", help="print the URN patterns the R2 pass excludes"
    )
    commands.add_parser(
        "edge-targets", help="print the URN patterns the edge pass targets"
    )
    analyse = commands.add_parser("analyse", help="report drift in previews")
    analyse.add_argument("--preview", type=Path, action="append", required=True)
    analyse.add_argument(
        "--environment", choices=sorted(stack.ENVIRONMENT_STACKS), required=True
    )
    analyse.add_argument("--pulumi-status", type=int, action="append")
    analyse.add_argument("--pulumi-stderr", type=Path, action="append")
    analyse.add_argument(
        "--nightly-equivalence",
        action="store_true",
        help="nightly only: treat a refreshed Contabo default firewall rule as noise",
    )
    analyse.add_argument("--output", type=Path, required=True)
    body = commands.add_parser("issue-body", help="render a report as Markdown")
    body.add_argument("--report", type=Path, required=True)
    body.add_argument("--run-url", required=True)
    body.add_argument("--kind", choices=("drift", "gap"), default="drift")
    gap = commands.add_parser("gap", help="check the previous scheduled run")
    gap.add_argument("--runs", type=Path, required=True)
    gap.add_argument("--current-run-id", required=True)
    gap.add_argument("--now", required=True)
    gap.add_argument(
        "--max-gap-hours", type=_positive_hours, default=DEFAULT_MAX_GAP_HOURS
    )
    block = commands.add_parser("prod-block", help="refuse prod up on test drift")
    block.add_argument("--issues", type=Path, required=True)
    return parser


COMMANDS: dict[str, Callable[[argparse.Namespace], int]] = {
    "matrix": _run_matrix,
    "refresh-excludes": _run_refresh_excludes,
    "edge-targets": _run_edge_targets,
    "analyse": _run_analyse,
    "issue-body": _run_issue_body,
    "gap": _run_gap,
    "prod-block": _run_prod_block,
}


def main(argv: Sequence[str] | None = None) -> int:
    """Run one subcommand; malformed input is a refusal (exit 2)."""
    args = _build_parser().parse_args(argv)
    try:
        return COMMANDS[args.command](args)
    except (OSError, ValueError) as error:
        print(f"contabo drift refused: {error}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

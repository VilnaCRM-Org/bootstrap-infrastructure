"""Item selection, rotation rules and ordered storage of the cluster secrets."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from _cluster_secrets_errors import ClusterSecretsError, UsageError
from _cluster_secrets_github import Gh

SEALING_NAMES = (
    "K3S_SEALING_KEY_PEM",
    "K3S_SEALING_CERT_PEM",
)


@dataclass(frozen=True)
class Item:
    """One generated unit; ``names`` are stored consecutively, in order."""

    label: str
    names: tuple[str, ...]


def resolve_rotate(items: Sequence[Item], tokens: Sequence[str]) -> set[str]:
    """Map ``--rotate`` tokens to item labels; refuse half of a pair."""
    labels = {item.label for item in items}
    by_name = {name: item for item in items for name in item.names}
    chosen: set[str] = set()
    for token in tokens:
        if token in labels:
            chosen.add(token)
        elif token in by_name:
            raise UsageError(
                f"{token} belongs to the pair '{by_name[token].label}'; "
                f"rotate it only as '--rotate {by_name[token].label}'"
            )
        else:
            raise UsageError(f"--rotate {token} is not an item of this command")
    return chosen


def refuse_existing(present: Sequence[Item], existing: set[str]) -> UsageError:
    """The refusal for names that already exist and are not rotated."""
    names = sorted(n for i in present for n in i.names if n in existing)
    return UsageError(
        f"already set in the environment: {', '.join(names)}; "
        "rerun with --rotate to replace them"
    )


def select_items(
    items: Sequence[Item], existing: set[str], tokens: Sequence[str]
) -> list[Item]:
    """Pick what to store: missing items, plus rotated ones; refuse silent overwrite."""
    chosen = resolve_rotate(items, tokens)
    present = [i for i in items if existing.intersection(i.names)]
    if present and not tokens:
        raise refuse_existing(present, existing)
    return [i for i in items if i not in present or i.label in chosen]


def escrow_state(done: Sequence[str], env_name: str) -> str:
    """Describe the escrow file against the stored sealing names."""
    stored = len(set(SEALING_NAMES) & set(done))
    if stored == len(SEALING_NAMES):
        return "valid"
    if stored:
        return (
            f"match the NEW key, but the stored sealing pair in {env_name} is "
            "INCONSISTENT; rerun with ROTATE=sealing before any reinstall"
        )
    return "STALE (neither sealing name was set)"


def failure_report(
    done: Sequence[str],
    pending: Sequence[str],
    escrow: Sequence[Path],
    env_name: str = "",
) -> str:
    """Names set, names not set and the escrow state after a failed set."""
    lines = [f"set: {', '.join(done) or 'none'}", f"not set: {', '.join(pending)}"]
    if escrow:
        paths = ", ".join(str(path) for path in escrow)
        lines.append(f"escrow files {escrow_state(done, env_name)}: {paths}")
    lines.append("rerun with --rotate for the names that were set")
    return "; ".join(lines)


def store(
    gh: Gh, env: str, values: dict[str, str], escrow: Sequence[Path] = ()
) -> list[str]:
    """Store values in order; on a failure report names and escrow paths only."""
    done: list[str] = []
    for name, value in values.items():
        try:
            gh.set_secret(env, name, value)
        except ClusterSecretsError as error:
            pending = [n for n in values if n not in done]
            raise ClusterSecretsError(
                f"{error}; {failure_report(done, pending, escrow, env)}"
            ) from None
        done.append(name)
    return done

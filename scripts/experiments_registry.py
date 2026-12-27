#!/usr/bin/env python3
"""Write ``experiments.json`` from the flag files of all services (S37.18, FR-100).

It lists each experiment whose flag can still serve a variant to somebody: not killed
and not disabled. One after its end date is ``ended``, and components/ab-analysis kills
it. It reads ``deploy/flags/<env>.yaml`` on ``main`` of every service of the tenant
catalog. A service without a flag file has no experiment. One malformed file fails the
run, so experiments_publish.py keeps the last good registry.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import _json_schema
from _flag_change import FLAG_PATHS
from _flag_file import (
    FlagFileError,
    end_date,
    ended,
    exposed,
    forced,
    qa_context,
    read,
)
from _flag_rules import EXPERIMENT_SCHEMA, structure
from _release_http import GitHub, HttpError, default_opener
from release_pr import RefusedError, catalog_services, main_commit
from release_record import ORG

HEADER = "x-vilna-variant"
EXPECTED_ERRORS = (RefusedError, FlagFileError, HttpError)


@dataclass(frozen=True)
class Registry:
    """Collects the experiments of all services."""

    github: GitHub
    now: datetime

    def build(self, services: Sequence[str]) -> dict[str, Any]:
        """Return the document; raise when one file is malformed."""
        sources = {
            f"{ORG}/{service}": main_commit(self.github, f"{ORG}/{service}")
            for service in services
        }
        document = {
            "schemaVersion": 1,
            "generatedAt": self.now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "sources": sources,
            "experiments": [
                entry
                for repo, commit in sources.items()
                for env in FLAG_PATHS
                for entry in self._experiments(repo, commit, env)
            ],
        }
        found = _json_schema.problems(document, _json_schema.load("experiments"))
        if found:
            raise RefusedError(f"the registry is not valid: {'; '.join(found)}")
        return document

    def _experiments(self, repo: str, commit: str, env: str) -> Iterator[Any]:
        path = FLAG_PATHS[env]
        found = self.github.file(repo, path, commit)
        if found is None:
            return
        try:
            flags = read(found[0]).flags
        except FlagFileError as error:
            raise RefusedError(f"{path} of {repo}: {error}") from None
        for name, flag in flags.items():
            problems = structure(name, flag)
            if not problems and "experiment" in flag:
                block = flag["experiment"]
                problems = _json_schema.problems(block, EXPERIMENT_SCHEMA, "experiment")
            if problems:
                raise RefusedError(f"{path} of {repo}: {name}: {'; '.join(problems)}")
            if "experiment" in flag and exposed(flag, name, env):
                yield self._entry(repo, env, name, flag)

    def _entry(self, repo: str, env: str, name: str, flag: Any) -> dict[str, Any]:
        block = flag["experiment"]
        forcing = {
            rule["variation"]
            for rule in flag.get("targeting", [])
            if forced(flag, rule, name, env)
        }
        started = date.fromisoformat(block["startDate"]) <= self.now.date()
        state = "ended" if ended(block, self.now) else "running"
        return {
            "key": name,
            "environment": env,
            "repository": repo,
            "owner": block["owner"],
            "state": state if started else "planned",
            "control": block["control"],
            "variants": [
                {
                    "name": variant,
                    "header": {
                        "name": HEADER,
                        "value": f"{name}={variant}",
                        "tokenClass": "shadow",
                    },
                    "qaContext": qa_context(name, variant)
                    if variant in forcing
                    else {},
                }
                for variant in flag["variations"]
            ],
            "startDate": block["startDate"],
            "maximumDurationDays": block["maximumDurationDays"],
            "endDate": end_date(block).isoformat(),
            "guardrails": block["guardrails"],
            **{key: block[key] for key in ("minimumSampleSize",) if key in block},
        }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate experiments.json.")
    parser.add_argument("--root", type=Path, default=Path(__file__).parents[1])
    parser.add_argument("--output", type=Path, required=True)
    return parser


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] = os.environ,
    opener: Any = None,
    now: datetime | None = None,
) -> int:
    """Write the registry, or nothing at all when a flag file is malformed."""
    args = _parser().parse_args(argv)
    github = GitHub(env.get("GH_TOKEN", ""), opener or default_opener())
    try:
        if not github.token:
            raise RefusedError("GH_TOKEN is not set")
        registry = Registry(github, now or datetime.now(timezone.utc))
        document = registry.build(catalog_services(args.root))
    except EXPECTED_ERRORS as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    args.output.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(f"{len(document['experiments'])} experiments")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

"""Whether a cluster follows the releases of a service (S8.1, issue 457).

Standard library only, because the jobs with the App token install nothing.
"""

from __future__ import annotations

import re
from pathlib import Path

from release_pr import REPOSITORIES, TENANTS_DIR

# A repository whose tenant has another name.
TENANTS = {repository: tenant for tenant, repository in REPOSITORIES.items()}


def is_deployed(root: Path, service: str, env: str) -> bool:
    """Return whether the tenant of the repository has ``deploy.<env>: true``."""
    file = f"{TENANTS.get(service, service)}.yaml"
    text = (root / TENANTS_DIR / file).read_text(encoding="utf-8")
    switch = rf"^ {{2}}deploy:\n(?: {{4}}.*\n)*? {{4}}{re.escape(env)}: true *$"
    return re.search(switch, text, re.MULTILINE) is not None

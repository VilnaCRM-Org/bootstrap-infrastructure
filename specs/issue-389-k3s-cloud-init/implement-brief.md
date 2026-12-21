# Implementation brief: issue 389 (S1.8)

Read first, in this order: `AGENTS.md`, `specs/issue-389-k3s-cloud-init/architecture.md`
(all sections; sections 9 and 10 override earlier text where they differ),
`specs/issue-389-k3s-cloud-init/epics-stories.md`, `research.md`.

Shared rules for every story:

- Worktree: `/home/kravtsov/Documents/VilnaCRM/bootstrap-infrastructure/.claude/worktrees/389-k3s-cloud-init-4d0901`.
  Other agents edit other files in the same worktree at the same time. Touch
  only your story's files. Preserve edits you did not make. Do not commit,
  push, stash or switch branches.
- Python 3.12 style of the repo (`from __future__ import annotations`, type
  hints, docstrings, ruff clean). New helper code is Python under `scripts/`;
  no new bash scripts. Run tools with `uv run ...`.
- Tests under `tests/unit/`, pytest, fakes only: no network, no credentials, no
  Docker. 100% line and branch coverage for every new module. Check how
  `make test-coverage` and `pyproject.toml` (`[tool.coverage]`, deptry config)
  list covered modules and add the new ones the same way the existing
  `contabo_*` modules are listed.
- Never print, log or write secret values. Tests use sentinel secret strings
  and assert they never appear in stdout, stderr or written files.
- At most two test processes at once, `-n 4` max if xdist is used.
- Validate with the narrowest targets: `uv run pytest tests/unit/test_<yours>.py
  --cov=scripts.<module> --cov-branch --cov-report=term-missing`, `uv run ruff
  check`, `uv run ruff format --check` on your files, plus `make
  test-dependency-hygiene` if you add imports between modules.
- End with: changed paths, commands run with results, coverage numbers,
  open risks.

# Story: S38.1 Contabo provider spike and guards

- T38.1.1 Reproduce the five issues on scratch servers (live run, evidence in the record).
- T38.1.2 Write the pre-apply checks (`scripts/contabo_preapply_guard.py`, unit tests at 100 percent branch coverage).
- T38.1.3 Record the wrapper-script fallback in `docs/spikes/contabo-provider.md`.

Acceptance criteria: the three of issue 749 (spike record per issue, pin guard needs re-sign, user data / image id replace-or-reinstall plus `ignoreChanges` verdict).
Depends on: S30.4 (met). Branch: `claude/749-contabo-provider-66e6c0`. Commit form `type(#749): subject`.

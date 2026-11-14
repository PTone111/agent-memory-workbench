# Changelog

## v0.1.1 (2026-11-12)

Fixes automatic user-message/reply capture by the installed guard start hook when the runtime workspace is separate from the installed package: the hook now locates the adjacent `agent-sync` scripts from the guard's own install directory instead of `runtime/tools`. Capture remains opt-in. Changed code: `tools/agent-guard/guard.py`; new regression tests: `tests/test_startup_capture.py`. v0.1.0 (commit `89d9fba`) is the earlier release and lacks this fix.

## v0.1.0 (2026-11-11)

First public release (commit `89d9fba`): provenance-linked capture, task-scoped holds, current-state recovery, task recall and lifecycle tools, optional hooks. See [docs/REVIEW.md](docs/REVIEW.md) and [docs/EVALUATION.md](docs/EVALUATION.md).

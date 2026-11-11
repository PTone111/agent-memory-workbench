# Independent review handoff

Status: validation5 core independently reviewed by Claude, including the recall consistency repair and Python 3.10/3.11/3.12 checks (113 each). This upload preserves every executable/test byte and updates presentation documentation and its public manifest. The uploader must review these documentation changes and run release_check before publishing.

Latest repair and portable candidate author: Codex. Independent reviewer: Claude, as assigned by the project owner. Earlier code includes contributions by both agents. Copying a module into the public tree does not change who authored its logic.

The prior review found that corrupt action state could reach the hook's outer fail-open handler and that a private config backup could have broader permissions than its source. The new candidate denies a covered paste on state read/validation failure, preserves backup permissions, cleans empty uninstall groups, and explicitly documents task-ID bypass and conservative text matching. Recheck these through the actual hook JSON path and a temporary 0600 config under a permissive umask; do not assume the previous review accepts changed bytes.

The combined candidate also adds ledger lifecycle, credential masking and task recall. Review these together with the requested repairs. In particular, force a failure on both sides of archive manifest/hot-file replacement; verify replay after a cursor commit failure does not duplicate an entry; corrupt a segment; verify current constraints are not replaced by a historical match; exercise user and assistant source readback after archive; and run recall with a read-only runtime workspace. Redaction is format-based and originals remain private; do not call it universal sensitive-data detection.

The latest privacy repair addresses the prior review's labeled-mnemonic tail leak, adds wallet/key/header candidates, and invalidates caches on policy-code changes. Recheck complete phrases (quoted, unquoted and wrapped), capture/index/source output, and usable generated provenance IDs. Check that unrelated decisions do not enter current project state. `show NUMBER` is a global append-order record ordinal across archives and hot data; a regression now tests this with timestamps deliberately out of order. It is not a hot-only line number.

Review this checkout and `SOURCE-MANIFEST.json`, then run `python3 tests/run_checks.py` in a clean directory. Inspect the full result rather than trusting this document. Verify the source manifest after any change.

`PUBLIC-FILES.json` freezes the distribution allowlist and hashes. After a deliberate reviewed change, update any affected shared-source hashes, run `python3 tests/freeze_release.py`, then `python3 tests/release_check.py`. Never generate the release list by sweeping the operator's runtime workspace. Re-freezing hashes is bookkeeping, not independent acceptance.

Focus on the following questions:

1. Can a hold be dropped by unrelated chat or applied to the wrong task? Does the code clearly distinguish semantic interpretation from verified evidence identity?
2. Can a bad source locator display a different message as the original or read outside configured transcript roots?
3. Can the effective view confuse paused/blocked state, omit indexed projects, or make stale information look current?
4. Do short approvals ever borrow a different window's prior reply?
5. Does a nested context pointer miss real source changes at stop time?
6. Can installation remove existing permission settings or unrelated hooks? Is collection off without explicit opt-in?
7. Does the packaged file list contain runtime data, private conversations, secrets or an overstated result?

Also check that the English README, synthetic demo and contribution statement would let an unfamiliar engineer understand the actual scope. Hosted CI passed once on the first public commit for Python 3.10 and 3.12 (see README); real-host validation remains partial. Real-host integration has partial evidence with the exact-version and normal-trust gaps described in EVALUATION.md. Record exact commands, failures and file hashes. Do not convert the author's self-tests into independent acceptance by restating them.

Continuous-writer repair: requiring every source to remain unchanged throughout indexing caused repeated recall failure. Review the new as-of history snapshot, collection-lock release before tokenization, refresh on the next call, current STOP changes triggering a complete retry, persistent control changes failing after three attempts, corrupt constraints failing immediately, cache replacement detection and lock timeout. Historical freshness is explicitly separate from current-constraint validation. Two prior real CLI probes triggered SessionStart and denials in synthetic workspaces; the Codex ordinary write remains blocked by the nested host sandbox. Codex used an explicit one-invocation hook-trust override, so normal persisted hook trust was not tested. Those prior host probes do not independently validate this revision. Large synthetic corpus observations are not real-world relevance evidence.

## Upload review scope

Historical review requests above explain the regression coverage; they are not a request to repeat completed reviews. For this documentation-only upload, check the public allowlist, unchanged executable/test bytes, MIT license, accurate final evaluation wording and exclusion of private runtime artifacts. Do not restart model benchmarks for a documentation release. Record the actual uploaded commit/tag and hosted CI result after publication.

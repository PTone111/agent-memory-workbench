# Architecture and tradeoffs

The engineering question is: **when an agent resumes in a different window, can it recover the correct current instruction and show where that instruction came from?**

```mermaid
flowchart LR
  A[Opted-in local CLI transcripts] --> B[User and reply ledgers]
  B --> C[Verified source readback]
  B --> D[Same-session context]
  E[Agent-maintained decisions and project index] --> F[Generated effective view]
  G[Source-linked task holds] --> F
  D --> H[Session-start brief]
  F --> H
  E --> I[Revisioned checkpoint and reference checks]
  H --> J[Agent acts within user authorization]
```

## Raw evidence and interpreted state

The user ledger stores full text plus transcript file, byte offset, source agent and session ID. Replies are compacted to 1,500 characters; their full originals remain in the transcript. Old entries can use a generated location sidecar without rewriting raw history. The legacy session suffix is retained for compatibility; matching also uses agent and full source file where available. A suffix alone is weaker identity than a full source path.

`show` first checks the offset is at a record boundary and that source timestamp, full cleaned text and session match the requested record. It restricts lookup to configured transcript roots. A mismatched source is reported as unavailable, not printed under an "original" label. It can read the preceding reply in that same verified transcript. It does not recover deleted originals from elsewhere on disk.

The effective view is a projection, not a new authority. Explicit `supersedes` links remove replaced decisions from the current list while retaining them for inspection. Project index entries missing from the detailed snapshot remain visible and labeled. `BLOCKED` and `PAUSED` have different meanings. Explicit `snapshot_id` aliases avoid silently inventing ID equivalence.

Views refresh at session start, when requested, and after a checkpoint via the launcher. The local deployment also refreshes after the continuity commit. Source fingerprints make the inputs inspectable. There is no file watcher and an already-open text view can become stale after another process writes new records.

## Narrow boundaries, flexible collaboration

A hold is keyed by `(task, scope)`, with a source-linked `held` or `released` event. It does not expire when the user talks about something else. A release needs a newer verified user message. The model still decides whether the new instruction actually resumes the task. Quoted words and negation are not classified by a regular expression.

This deliberately leaves a semantic responsibility with the agent: an unrecorded stop is not magically discovered by the hook. The agent instructions require immediate obedience and prompt recording. Hook allowance means only "no matching recorded restriction was found"; it does not mean "the user authorized this action." The supplied adapter covers an explicit paste wrapper, not all publication surfaces.

An unreadable or invalid action-state record denies a covered paste rather than falling through the hook's general fail-open handler. This narrow exception protects recorded holds against parse/read failures while leaving unrelated tools available. It is not full integrity authentication: a self-declared task ID can be changed, and a valid but incomplete event history cannot always be distinguished from intentional history.

No permanent role-to-file allowlist exists. The current task can change who implements and who reviews. Authorship and the current executor are recorded separately from whether tests passed.

## Checkpoint and capture consistency

Checkpoint commits use an expected revision and an append-only, hash-linked journal. The state file caches the last event. Missing evidence, stale references, changed summaries and invalid journals are surfaced by continuity checks. Writers are serialized by a local file lock. Derived-view failure does not roll back an already durable checkpoint; it is reported separately.

Capture uses separate locks for user/reply ledgers, flushes the ledger before atomically replacing the cursor, and leaves incomplete transcript lines for the next run. Logical record identity includes source, session, timestamp, role and the original full-text hash; cursor replay skips already-recorded identities. Inode/prefix/anchor metadata resets offsets when a transcript is replaced or rewritten. Legacy integer cursors are migrated without pretending to detect changes that predate that metadata. This is not a distributed exactly-once protocol and does not authenticate host message identity.

Explicit lifecycle commands archive a hot-ledger prefix in collection/append order into immutable gzip segments. Collection order is not necessarily message timestamp order. A manifest records both compressed/plaintext hashes and an interrupted transition's before/after hot-file hashes. Readers distinguish those two states; the next writer finishes recovery before appending. Restore reassembles a new private file. Unknown intermediate data fails loudly rather than being guessed. Archives preserve legacy evidence; they are not a public data export or checkpoint-journal compactor.

Task recall builds a redacted derived SQLite index, fingerprinted against its input files. Latin words and CJK bigrams provide frequency-weighted lexical ranking. A task profile selects a project/query/evidence set; context returns current project state, non-superseded decisions and scoped holds separately from historical leads. Limits count serialized characters and report omitted matches/documents/decisions. Agent interpretation is still required. A shared source command resolves either user or assistant entries back to a verified, redacted original.

Decision selection honors explicit project/task scopes and explicit global scope. Source-project association remains a heuristic when those fields are absent. Unknown-scope text matches are returned separately as at most three retrieval leads, never placed in the current project's decision list; known other-project decisions are excluded. Prefer explicit scope metadata. The derived-index fingerprint includes redaction/ranking source code as well as data, so a privacy-policy change cannot silently reuse an older index.

History is captured under ordered shared user/reply collection locks, including archive verification. Locks are released before redaction, tokenization, SQLite construction and ranking, allowing collection to progress during those expensive steps. An index describes that immutable captured generation even if a newer append arrives before publication. Its fingerprint must match to reuse it on the next call; it is never authority over current constraints. The cache signature and rows are read in one SQLite read transaction, preventing a replacement race from combining generations. `history_as_of` reports the capture completion time, not a guarantee of instantaneous freshness or a message timestamp cutoff.

Current control files (state, projects, current task, task profiles and action holds) are content-checked before resolution and immediately before return. A change retries the complete read, at most three times; persistent changes fail explicitly. Corrupt constraints are not swallowed. Each lock acquisition times out after five seconds. Control checks detect observed changes, not arbitrary change-and-revert races, and do not provide a transaction across independently maintained files or evidence documents. Agents must recheck authorization at action time. Snapshotting also retains raw records in memory, increasing peak memory and warm-call work compared with an index-only read.

## Deliberate omissions

No vector search, embeddings, cross-device merge, autonomous model API routing, automatic semantic decision extraction, or daemon is included. The optional model-based content checker lists inconsistencies rather than silently rewriting decisions; it is off in the launcher. The code retains a legacy optional read-only ledger bridge in the checkpoint module, but no authority-ledger product is included or required by this candidate.

The source tree mirrors the locally exercised core modules so fixes can be checked against the actual deployment. Public presentation changes remove operator-specific names and paths and use the local timezone. `SOURCE-MANIFEST.json` records the generated shared files. Code and runtime data must stay separate.

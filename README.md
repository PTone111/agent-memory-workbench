> **v0.1.1.** Fixes automatic user-message/reply capture by the installed guard start hook when the runtime workspace is separate from the installed package: the hook now locates the adjacent `agent-sync` scripts from the guard's own install directory instead of `runtime/tools`. Capture remains opt-in. Changed code: `tools/agent-guard/guard.py`; new regression tests: `tests/test_startup_capture.py`. v0.1.0 (commit `89d9fba`) is the earlier release and lacks this fix.

# Agent Memory Workbench

**Resume Claude Code / Codex work without losing the real decision.** A Claude Code skill and CLI that keeps your messages linked to their original transcripts, remembers task-scoped stops, and rebuilds "what is decided now" when you switch windows or agents. Local, stdlib-only Python, no API key.

```
/plugin marketplace add A-Tao990/agent-memory-workbench
/plugin install agent-memory-workbench@agent-memory-workbench
```

Or try the CLI directly: `python3 workbench.py --root /tmp/awb-demo demo` ([two-minute walkthrough](#try-it-in-two-minutes)). Honest scope: it targets provenance and handoff errors, and a small evaluation found no consistent performance gain ([details](docs/EVALUATION.md)).

A local, inspectable memory and handoff workbench for a person working with Claude Code and Codex. It keeps user messages linked to their original transcripts, records task-scoped holds, and regenerates a shared view of decisions and project state.

**Status: reviewed engineering candidate, first public release on 2026-11-11.** The validation5 core received independent review within the John–Claude–Codex team, with 113 checks passing on each of Python 3.10, 3.11 and 3.12. This upload changes documentation only; the reviewed executable and test files are unchanged. No API key, vector database or model call is needed for the demo and mechanical tests. A hosted GitHub Actions run on the first public commit (`06acdaf`) passed on Python 3.10 and 3.12; Python 3.11 is not in the CI matrix and rests on the earlier isolated local run. Complete real-host hook validation remains pending.

A small synthetic two-model evaluation found **no consistent performance gain** from supplying workbench context. Both models preserved recorded stops in the tested cases. See [evaluation and limitations](docs/EVALUATION.md) for denominators, incomplete jobs and interpretation limits.

## Why this exists

In real work, an agent can recover fluent text while recovering the wrong decision: a short "yes" gets paired with another window's suggestion, an old summary overrides a newer instruction, or "blocked on input" is rewritten as "the user paused the project." This project makes those handoff errors inspectable and testable.

It focuses on **provenance and current-state recovery**, not on claiming that arbitrary long-term memory has been solved. There is no evidence here of superiority to commercial memory systems or of general improvements in model reasoning.

## Try it in two minutes

```sh
python3 workbench.py --root /tmp/memory-workbench-demo demo
python3 workbench.py --root /tmp/memory-workbench-demo doctor
python3 workbench.py --root /tmp/memory-workbench-demo show 2026-01-01T10:00
python3 workbench.py --root /tmp/memory-workbench-demo effective
python3 tests/run_checks.py
```

Use a new demo directory each time. The demo creates synthetic transcripts and a real checkpoint journal in the temporary workspace. It shows that an announcement remains held after an unrelated question, another task stays outside that hold, and a project blocked on a fixture is not user-paused. The browser tool is a protocol fixture: no browser starts and nothing is posted.

## What is implemented

| Layer | Behavior | Important limit |
|---|---|---|
| Capture | Redacted new records, full-text identity hashes, source-aware cursors, replay deduplication | Known credential formats only; old evidence is not silently rewritten |
| Provenance | Original file, byte offset, session identity; verify timestamp and full text before displaying an original | Missing or changed originals fail explicitly; hashes are not signed attestations |
| Context | Same-session reply pairing, including old source mappings | Unknown session identity stays unknown; it is not guessed from neighboring timestamps |
| Current state | Explicit decision replacement, complete project index, separate blocked/paused lists, source fingerprints | Agents still decide scope and write summaries; this is not automatic semantic truth |
| Task boundary | Program-written held/released events with verified user evidence | The agent must interpret and record the stop/resume; this is not a natural-language authorization classifier |
| Checkpoint | Compact snapshots, optimistic revision checks, hash-linked journal, reference checks | Local corruption checks do not resist complete-directory rollback or a malicious operator |
| Lifecycle | Immutable gzip segments, verified manifests, recoverable archive transitions, private restore-to-new-file | Original transcripts stay external; no indefinite storage or cross-device-source guarantee |
| Task recall | Ranked Latin/CJK lexical retrieval, active task profile, current state and source-linked history, output budget | Ranking is not semantic truth; history is explicitly labeled as leads |
| Hooks | Session context, protected-file editing checks, scoped paste-intent check, Claude stop reminder | Cooperative hooks are not an OS sandbox; wrappers, shell writes and unsupported tools can bypass checks |

See [architecture and design choices](docs/ARCHITECTURE.md), [evaluation](docs/EVALUATION.md), and [privacy and limits](docs/PRIVACY.md).

## Use with your own workspace

Keep runtime data outside this source checkout:

```sh
python3 workbench.py --root /path/to/private-workspace init
```

Transcript collection is **off by default**. To opt in, initialize a fresh workspace with `--source-home /path/to/your/home --collect-transcripts`. This reads `.claude/projects/*/*.jsonl` and interactive `.codex/sessions/*/*/*/rollout-*.jsonl` under that source home. It does not copy credentials. The source home and runtime root may differ. Original transcripts must remain available at that source home for source verification.

`sync --source-home ...` explicitly collects once using the source home recorded at initialization. `brief --agent claude` or `brief --agent codex` provides context. User-facing CLI documentation is English; some shared diagnostic text is currently Chinese. This bilingual prototype does not yet have a complete localization layer.

New capture masks labeled mnemonic phrases (the complete quoted value, a consecutive 12–24-word phrase, or the rest of the line), credential assignments, token prefixes, bearer headers, PEM keys, hex/Base58 key candidates, Chinese password labels, AWS access IDs, JWT-shaped values, Cookie headers and URL credentials. Original transcripts remain private and unchanged; full-text hashes verify identity without requiring secret text in the new ledger. `show`, `source`, recall results and the derived SQLite index mask these patterns too. Policy/code fingerprints invalidate older cached indices when detection changes. Existing ledger records are not retroactively rewritten. Arbitrary personal information and unknown secret formats may still pass through.

Unlabeled word-list mnemonics are not detected. Standalone 64-hex candidates can also be ordinary hashes, and a Base58 value decoding to 64 bytes is only a key candidate. These conservative checks can mask benign data; they are not cryptographic validation. Generated provenance IDs/checksums in the recall protocol remain usable. Shorter unlabeled Base58 values cannot reliably be distinguished from public addresses and are not treated as private keys solely by shape.

## Task recall and private lifecycle

```sh
python3 workbench.py --root /path/to/private-workspace remember-task \
  --task export-recovery --project YOUR_PROJECT_ID --query 'export recovery archive' --activate
python3 workbench.py --root /path/to/private-workspace recall --limit 6 --budget 10000
python3 workbench.py --root /path/to/private-workspace source --id RECORD_ID_FROM_RECALL
python3 workbench.py --root /path/to/private-workspace lifecycle rotate --ledger users --keep 500
python3 workbench.py --root /path/to/private-workspace lifecycle verify --ledger users
python3 workbench.py --root /path/to/private-workspace lifecycle restore --ledger users --output /path/to/NEW-private-history.jsonl
```

Projects must first exist in `memory/PROJECTS.json`. `--activate` selects the task and project context without changing permissions. Recall can also take an explicit `--query`, `--project` and `--task`. It returns current project state/decisions, task-scoped and other-task holds with explicit scope labels, project documents, ranked historical snippets and exact provenance IDs. A session brief includes a few historical leads when the current project is known; full context is available through `recall`. Unknown relevance is not treated as authorization. The budget counts serialized characters, not model tokens; omitted sections are counted.

The derived index is local SQLite through Python's standard library. It rebuilds when source fingerprints change and never becomes an authority over the ledgers. Matching uses Latin words and CJK bigrams with frequency-based weights, not embeddings. `source --id` verifies a user or assistant original and masks known sensitive spans. Missing/deleted originals remain unavailable; they are not invented from a summary. Hash-backed records may be relocated within the same allowed file, up to 64 MB, only when exactly one identity matches.

Read-only sessions can read existing archive locks without write access. If the derived index cannot be written, recall falls back to an in-memory snapshot scan. Recall copies history under shared collection locks and releases them before tokenization, indexing and ranking. Results carry `index.history_as_of`; newer records may arrive after that snapshot and are included on the next call. Current decisions and stops are checked separately for changes. Indexing/ranking still scans the corpus; large-history latency and memory remain limitations.

Archiving is explicit, under the same writer lock as capture. It moves a prefix in collection/append order into immutable, checksummed gzip segments while retaining a configurable hot tail. Append order can differ from message timestamp order; this is not selection of the chronologically oldest messages. All ledger consumers read archived plus hot records. `show NUMBER` uses a global 1-based record ordinal across that combined append order, not a hot-file line or timestamp rank. Prefer a UTC timestamp prefix or `source --id` for stable provenance. A pending manifest transition can be read without duplicate prefix replay and completed by the next writer. Restore writes a new private file and refuses to overwrite one. Archives can retain sensitive legacy evidence and are never public exports. The checkpoint journal is a separate format and is not compacted by these commands.

Edit `memory/AGENT-CURRENT.json` for your current goal and current project context, and `memory/PROJECTS.json` for project roots and context files. They are agent-maintained records, not a source of new permission. Optional `snapshot_id` maps an index entry to a legacy snapshot project ID. Start a real decision snapshot from your actual user instructions; the demo's decisions are fictional and must not be adopted as your own.

For a real task hold, an agent interprets the instruction, then records it:

```sh
python3 workbench.py --root /path/to/private-workspace action-state held \
  --task announcement --quote EXACT_USER_UTC_TIMESTAMP --actor codex \
  --reason 'The user stopped this announcement task.'
```

`released` uses the same command and requires a new, verified user message that actually resumes the task. The program verifies the message identity; it cannot judge whether the reason is honest or semantically correct. Supply `task_id` in a covered tool payload or `AGENT_TASK_ID` in the hook environment. Missing task identity with a relevant hold requests context instead of guessing. `config/roles.example.json` contains an example paste-tool pattern; adapt it to your actual wrapper. **This example pattern does not cover arbitrary browsers, Git pushes or other publication tools.** A paste-intent log does not mean anything was published.

Task IDs are supplied by the cooperating agent: choosing another ID can bypass a hold. They are not authenticated task identities, so this is not an adversarial enforcement boundary. If the action-state file cannot be read or validated, a covered paste is denied and asks for evidence-based repair; unrelated hooks keep their existing fail-open behavior. The command matcher is conservative text matching, not a shell parser: even `echo 'post_tool.py paste-file draft.txt'` can be treated as a paste. Unsupported wrappers or other paste methods may instead escape coverage. This tradeoff is explicit; adapt and test the pattern for your actual command interface.

## Hook installation and removal

Installation is explicit and affects only managed hook entries; existing permissions and unrelated hooks are preserved. A content-addressed config backup is saved beside the config with the source file's permissions. Choose the real config path used by your CLI:

```sh
python3 workbench.py --root /path/to/private-workspace install --agent claude --config /path/to/claude/settings.json
python3 workbench.py --root /path/to/private-workspace install --agent codex --config /path/to/codex/hooks.json
python3 workbench.py --root /path/to/private-workspace uninstall --agent codex --config /path/to/codex/hooks.json
```

Review and trust the hook through the host CLI UI if required. The installer does not auto-approve trust, change permissions, enable a model subscription, or verify that a running host accepted the hook. The tests exercise hook JSON protocols and temporary config files; a host integration must also be checked in a new real session. Reference schemas: [official OpenAI hooks documentation](https://learn.chatgpt.com/docs/hooks), [Claude Code hooks reference](https://code.claude.com/docs/en/hooks).

Daily model-based content review is optional and disabled in this launcher. `tools/agent-guard/daily_check.py` is provided for manual inspection; calling it without `--dry-run` invokes the operator's Claude CLI and can consume its quota. Weekly comparison and API orchestration are not included.

## Contributions and authorship

The repository owner identified the user problems, set boundaries, and directed iterations through hands-on use. Claude and Codex contributed implementation and review in alternating roles. The validation5 repair and portable candidate were authored by Codex and independently reviewed by Claude. The r3 evaluation harness and runs were authored/executed by Claude and independently accepted by Codex with report corrections. These are reviews within one collaborating team, not external certification. Author self-tests remain labeled as self-tests. See [review checklist](docs/REVIEW.md).

This is a practical engineering portfolio project. It is not affiliated with, endorsed by, or an implementation of private research from OpenAI or Anthropic. Useful next evidence would be independent installation feedback, longer real-use traces with consent, and a controlled evaluation of how much the view and session brief each contribute.

MIT licensed. Runtime conversations are not part of the license grant or this repository.

Continuous history appends do not invalidate an already captured historical snapshot. A current-constraint or cache-generation race is retried up to three times, then fails explicitly; malformed constraints still fail immediately. Each recall lock acquisition has a five-second timeout. This is a local cooperative-lock protocol, not a distributed transaction or protection against writers bypassing the locks. The lexical historical matches span projects, so ambiguous queries can contain unrelated projects even when current decisions are scoped. Hexadecimal values with 64 digits (including some public transaction hashes) are conservatively masked as key candidates.

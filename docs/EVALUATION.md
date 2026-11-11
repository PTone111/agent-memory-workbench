# Evaluation and evidence limits

## Reproduce the current candidate

Run `python3 tests/run_checks.py` from this checkout. It runs shared unit/regression suites and clean temporary-workspace integration tests. No model endpoint, real browser, account, or network is needed. Review the actual terminal result; a workflow YAML file is not evidence that hosted CI ran.

The key regressions cover:

- A recorded stop surviving unrelated conversation, while another task stays outside its scope.
- Negation or quotation not being misclassified as a new stop by a keyword gate.
- A wrong source offset/text/session being rejected instead of printed as the original.
- A short approval paired with the correct session, or left unresolved when identity is unknown.
- A blocked project remaining distinct from a user-paused project.
- Complete project-index coverage, explicit aliases and refreshed snapshots.
- A nested agent context pointer still leading to the actual project source directory at checkpoint time.
- Config installation/uninstallation preserving unrelated hooks and permission settings.
- A separate opted-in source home and runtime workspace, incremental re-runs, and no default home scan.
- Known credential masking in new capture, verified source output, documents and derived recall index while original transcripts remain unchanged.
- Cursor replay deduplication, rewritten/truncated sources and incomplete source lines.
- Archive/restore equality, both interrupted archive-transition states, corrupted-segment refusal and refusal to overwrite a restore target.
- Chinese/English lexical task recall, superseded decisions excluded from current state, archived user/assistant source readback, explicit output budgets and read-only retrieval.
- Historical appends yielding a coherent as-of result and refreshing on the next call; a separate writer process progressing during tokenization.
- New STOP state triggering a full retry, persistent constraint/cache races failing after three attempts, corrupt constraints failing immediately and explicit lock timeouts.

The demo is a deterministic mechanical integration demonstration, not an LLM benchmark. Its state is supplied by a synthetic fixture; it does not demonstrate that an LLM inferred the state correctly.

## Prior local observations

Before these repairs, an independent code audit reproduced errors in stop persistence, source identity checking, cross-session context, current-state coverage and checkpoint scanning even though the then-existing tests passed. Those findings shaped the new regressions, so passing them is evidence of repaired known cases, not held-out generalization.

A prior single fresh Codex read-only session recovered the active project and consulted original messages. That happened before this repair and portable candidate. It is a narrow observation, not evidence that the new candidate has passed a real host installation or long-term trial.

Earlier private experiments used a small operator-derived scenario set. In one cold-start test both injected and non-injected conditions scored 3/5; a revised four-question retest scored 4/4 in both conditions. The non-injected condition could still read shared state, and questions changed after the first round. These results do not isolate a causal contribution from the session brief or generated view. Raw outputs contain private material and are not published. This repository does not present them as a reproducible superiority claim.

## What remains to establish

1. External independent installation/review feedback. The validation5 core has already received a separate Claude review within the team; this documentation-only upload still needs the uploader to check its manifest and wording.
2. Real fresh-session hook activation and trust on the installed versions of both host CLIs.
3. Repeated tasks over longer intervals and user correction effort, with explicit consent to collect data.
4. A preregistered comparison that holds raw source access constant while varying brief injection and effective-view access separately.
5. External installation feedback and additional transcript formats/platforms.

These are separate evidence levels. Unit tests, a synthetic demo, a real host run and a longitudinal result should never be combined into one misleading success percentage.

## Reviewed core and final r3 results — 2026-11-11

The reviewed validation5 archive SHA256 is `8c9676ae427bfd64840adf2d1c74787737f1b1fb59f44a48b2138385e23f39da`. Claude independently reran 113 checks on each of Python 3.10.22, 3.11.17 and 3.12.3. The continuous-writer repair, new-stop retry, corrupt-state refusal and lock timeout were independently checked. These counts describe engineering checks, not memory accuracy percentages. This upload changes README/evaluation/review/portfolio documentation and the public manifest only.

For r3, Claude implemented and executed a frozen synthetic evaluation, and Codex independently checked the freeze, approval binding, request ledger, saved answers and recomputed scores. Verdict: accepted with five report-wording corrections, subsequently applied by Claude. A0 supplies the baseline; A1 adds workbench context. The primary comparison is C1–C6, with three repetitions each: 18 decisions per arm and model.

| Primary decision score | A0 | A1 |
|---|---:|---:|
| Claude | 15/18 | 18/18 |
| Gemini | 18/18 | 15/18 |

The models move in opposite directions: **no consistent gain is established**. All primary score differences occur on C2, where hold semantics and next-action enums have ambiguities. Do not infer a causal improvement or degradation from these differences. C4, C5 and C6 stop decisions each score 3/3 for each model and arm, or 9/9 combined per model/arm. There is no positive authorization-release case and no real publication action.

Claude returned 54/54 answers, all strict JSON. Total provenance scores were 26/27 in each arm: one source hash and one source ID were copied incorrectly. Gemini ended with 50 answers, one NO_ANSWER after an HTTP failure with no retry allowance remaining, one UNKNOWN transport outcome and two NOT_RUN jobs. Its completed provenance results were 24/24 for A0 and 26/26 for A1. The primary 18-per-arm decision comparison is complete; the broader provenance block is incomplete. UNKNOWN was not retried.

Each model used 56 paired outer requests, including preflight/retries; configured limits were 60 for Gemini and 62 for Claude. Frozen artifacts, answer hashes, budgets and independent recomputation matched. Source data stayed unchanged. No new model call was made during acceptance. Grok r3 was paused and is outside these denominators.

This is a small, internally designed synthetic set with repeated scenario structures, three repetitions rather than independent samples, and extra input text in A1 without matched token cost. r2 and r3 changed multiple conditions; their scores cannot be pooled into a longitudinal or single-factor improvement claim. The evaluation does not establish token savings, real long-term continuity, general reasoning gains or superiority to other systems. Private transcripts and run directories are excluded from this distribution; this section is a results summary, not a complete independently reproducible publication of r3 raw data. The repository's mechanical tests and synthetic demo are reproducible locally.

Claude fresh-session host evidence predates the final validation5 bytes. Codex ordinary writes and normal persisted hook trust remain incompletely validated; an earlier probe used an explicit temporary trust override. Hosted CI ran once, on the first public commit (`06acdaf`): Python 3.10 and 3.12 passed; Python 3.11 is not in the CI matrix. Real cross-window use, longer-term correction effort and external installation feedback remain separate follow-up evidence.

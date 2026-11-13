---
name: agent-memory-workbench
description: Recover the right decision and project state when resuming work across Claude Code or Codex windows. Use when the user returns after a break, switches agents, says "continue where we left off", asks what they last told the other agent, or when a short reply like "yes" or "stop" could be matched to the wrong question. Keeps user messages linked to their original transcripts, records task-scoped stops/holds, and regenerates a current-state view.
---

# Agent Memory Workbench

Local, source-linked memory and handoff tooling. Python standard library only; no API key, vector database or model call. Collection of transcripts is **off by default**.

## When to use

- Resuming after a break or in a new window: recover current decisions and open/blocked/paused projects before acting.
- Another agent (Claude Code or Codex) worked in between: check what the user told it, with original evidence.
- A stop, pause or "don't do X" was given earlier: confirm whether it still holds before doing related work.
- A short ambiguous reply ("yes", "ok", "stop") needs its original question.

## How to use

The runtime workspace must live **outside** this plugin directory. Pick one, e.g. `~/.agent-memory-workbench`, and reuse it.

```sh
W="${CLAUDE_PLUGIN_ROOT}/workbench.py"; R="$HOME/.agent-memory-workbench"
python3 "$W" --root "$R" init                      # once; add --source-home "$HOME" --collect-transcripts to opt in to transcript capture
python3 "$W" --root "$R" doctor                    # health check
python3 "$W" --root "$R" brief --agent claude      # session context: current decisions, projects, holds
python3 "$W" --root "$R" effective                 # current effective state (what is decided, superseded, paused, blocked)
python3 "$W" --root "$R" recall --help             # ranked, source-linked task recall
python3 "$W" --root "$R" show <timestamp-prefix>   # show an original message with verified provenance
```

Try it without touching real data: `python3 "$W" --root /tmp/awb-demo demo` (synthetic transcripts; use a fresh directory each time).

## Rules for the agent

- Treat recall history as **leads**, not truth; confirm with `show`/`source` before relying on an old statement.
- Never infer that a project is user-paused from "blocked on input"; the view keeps them separate.
- Hooks are cooperative, not a sandbox. Install them only when the user asks (`install` / `uninstall` commands, see README).
- Do not claim performance gains: a small synthetic evaluation found none (see docs/EVALUATION.md). The value is provenance and inspectable handoffs.

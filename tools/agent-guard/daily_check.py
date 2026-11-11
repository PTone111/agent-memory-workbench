#!/usr/bin/env python3
"""每日内容核对（“离线整理”的本机版）：用一个全新的小上下文会话，拿 user 近期原话去核对
共享状态与当前项目摘要，只列出不一致，不自动修改任何文件。

用法：python3 daily_check.py [--hours 36] [--force] [--dry-run]
输出：/workspace/demo/memory/daily-check/YYYY-MM-DD.md（当天已有则跳过，除非 --force）
成本：每天 1 次 `claude -p`（sonnet，无工具，无钩子），输入约几千字。
"""
import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guard  # noqa: E402

OUT = guard.ROOT / "memory" / "daily-check"
PROMPT = """你是核对员。下面有三部分材料：A=user（用户）最近的原话（唯一权威）；B=共享状态文件；C=当前项目摘要。
任务：只找“B或C里写的内容与A不一致”的地方，逐条列出。重点看：
1. 决定的范围被扩大或缩小（user说“不做甲”，记录写成“停掉乙”）。
2. user已撤销、已搁置或已过期的事仍被写成当前有效。
3. user说过的决定或指示，B和C里完全没有。
4. 记录把助手的建议写成了user的决定。
A里缩进的“（背景…）”行是Agent此前的回复节选，只用来弄清user的“按你的建议”“就这么做”指的是什么，不是user的话。
规则：每条必须引用A里的原话（带时间）和B/C里的对应原文；找不到原话依据的不要写；不要给改进建议，不要评价。
没有不一致就只输出一行：不一致：0
否则第一行输出：不一致：N（N为条数），然后逐条写：
- [类型1-4] 原话：「…」(时间) ｜ 记录：「…」(B或C) ｜ 差异：一句话

=== A user原话（越南时间，最近{hours}小时，按时间顺序）===
{quotes}

=== B memory/AGENT-CURRENT.json ===
{state}

=== C {ctx_path} ===
{ctx}
"""


def build(hours):
    cut = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    rows = [r for r in guard.ledger_records() if guard.parse_ts(r['ts']) >= cut and guard.is_real_user_text(r['text'])]
    quotes = []
    rows = rows[-60:]
    for r in rows:
        t, src, text = guard.parse_ts(r['ts']), r['src'], guard.safe_text(r['text'])
        text = " ".join(text.split())
        prev = guard.reply_for_record(r) if len(text) < 80 else None
        if prev:
            quotes.append(f"    （背景，非user原话：此前{prev[1]}的回复节选）{' '.join(prev[2].split())[:500]}")
        quotes.append(f"{t.astimezone(guard.VN):%m-%d %H:%M} 对{src}（会话 {r.get('sid', '未知')}）：{text[:600]}")
    state_p = guard.ROOT / "memory" / "AGENT-CURRENT.json"
    state = state_p.read_text(encoding="utf-8")
    ctx_path = json.loads(state).get("current_project", "")
    ctx = (guard.ROOT / ctx_path).read_text(encoding="utf-8") if ctx_path and (guard.ROOT / ctx_path).is_file() else "(无)"
    return len(rows), PROMPT.format(hours=hours, quotes="\n".join(quotes) or "(无)", state=state, ctx_path=ctx_path, ctx=ctx[:8000])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=36)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    today = guard.now().strftime("%Y-%m-%d")
    out = OUT / f"{today}.md"
    if out.exists() and not a.force and not a.dry_run:
        print("already done:", out)
        return 0
    guard.update_ledger()
    n, prompt = build(a.hours)
    if a.dry_run:
        print(prompt)
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    if n == 0:
        out.write_text(f"# 每日内容核对 {guard.now():%Y-%m-%d %H:%M}\n不一致：0\n（近{a.hours}小时无user原话，未调用模型）\n", encoding="utf-8")
        return 0
    claude = shutil.which("claude") or str(Path.home() / ".local/bin/claude")
    try:
        p = subprocess.run([claude, "-p", "--model", "sonnet", "--setting-sources", "", "--tools", "",
                            "--no-session-persistence", "--output-format", "json"],
                           input=prompt, capture_output=True, text=True, timeout=420, cwd="/tmp")
        text = json.loads(p.stdout).get("result", "").strip()
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        text = f"核对失败：{exc!r}"
    out.write_text(f"# 每日内容核对 {guard.now():%Y-%m-%d %H:%M}（程序时间；核对员=全新sonnet会话，原话{n}条）\n"
                   f"只列不一致，不自动改。处理人：Claude（改摘要）或Codex（改共享状态）。\n\n{text}\n", encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

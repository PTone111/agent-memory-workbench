#!/usr/bin/env python3
"""本机协作守卫（user + Claude + Codex，同一台电脑）。仅标准库，不联网。

子命令：
  now                         打印程序时间（写记录用，禁止凭印象写时间）
  brief --agent claude|codex  打印会话开场简报（纯文本）
  lint                        检查本机状态文件的过期/矛盾/流水账
  hook session-start --agent A   供 SessionStart 钩子调用（读stdin JSON，输出hook JSON）
  hook pre-tool-use  --agent A   供 PreToolUse 钩子调用（越权写入、未过目草稿 -> deny）

设计取舍：受覆盖粘贴的停止状态读取/校验失败时拒绝；其它内部错误放行并在stderr留痕。
已知限制：只拦 Write/Edit/apply_patch 的目标路径与 paste-file；Bash里用重定向写文件、用keys逐字输入不在拦截范围。
"""
import argparse
import datetime as dt
import fnmatch
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get("AGENT_GUARD_ROOT", Path(__file__).resolve().parents[2]))
HERE = Path(__file__).resolve().parent
VN = dt.datetime.now().astimezone().tzinfo
PATCH_PATHS = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$", re.M)
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
PASTE = re.compile(r"daily_firefox_ui\.py\b[^|;&]*\bpaste-file\s+(\"[^\"]+\"|'[^']+'|\S+)")
STAMP = re.compile(r"(20\d\d-\d\d-\d\d)[ T](\d\d):(\d\d|\dx|xx)")


def now():
    return dt.datetime.now(VN)


def load_roles():
    return json.loads(Path(os.environ.get("AGENT_GUARD_ROLES", HERE / "roles.json")).read_text(encoding="utf-8"))


def rel(path, cwd=None):
    """工作区内相对路径；不在工作区内返回 None。"""
    p = Path(path)
    if not p.is_absolute():
        p = Path(cwd or os.getcwd()) / p
    try:
        return os.path.normpath(p).replace(str(ROOT) + "/", "", 1) if os.path.normpath(p).startswith(str(ROOT) + "/") else None
    except ValueError:
        return None


def rel_real(path, cwd=None):
    """符号链接解析后的真实路径（相对工作区）；不在工作区内返回 None。目标文件还不存在时解析已存在的上级目录。"""
    p = Path(path)
    if not p.is_absolute():
        p = Path(cwd or os.getcwd()) / p
    rp, rroot = os.path.realpath(p), os.path.realpath(ROOT)
    return rp[len(rroot) + 1:] if rp.startswith(rroot + "/") else None


def match(relpath, patterns):
    return any(fnmatch.fnmatch(relpath, pat) for pat in patterns)


def write_verdict(agent, relpaths, roles):
    """只拦“程序写的原始记录”：字面路径和符号链接解析后的真实路径，任何一个命中都拒绝。其余文件不按模型名限制。"""
    protected = roles.get("protected_write", [])
    for r in relpaths:
        if r and match(r, protected):
            return f"{r} 是程序写的原始记录（原话库/回复库/对外动作日志），不手改；需要更正请另存说明文件。"
    return None


# ---------- 原话库 ----------
def ledger_module():
    spec = importlib.util.spec_from_file_location("guard_user_ledger", ROOT / "tools/agent-sync/user_ledger.py")
    # Isolated tests may override ROOT without copying installed source code.
    if not Path(spec.origin).is_file():
        spec = importlib.util.spec_from_file_location("guard_user_ledger", HERE.parent / "agent-sync/user_ledger.py")
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    module.H = ROOT
    module.LED = ROOT / "memory/USER-LEDGER.jsonl"
    module.INDEX = ROOT / "memory/USER-LEDGER-INDEX.jsonl"
    return module


def ledger_records():
    return sorted(ledger_module().located_rows(), key=lambda r: parse_ts(r["ts"]))


def ledger_rows():
    rows = []
    try:
        for r in ledger_module().store.iter_records(ROOT / 'memory/USER-LEDGER.jsonl'):
            try:
                rows.append((parse_ts(r["ts"]), r.get("src", "?"), safe_text(r.get("text", ""))))
            except (ValueError, KeyError):
                continue
    except OSError:
        pass
    rows.sort(key=lambda x: x[0])
    return rows


_SAFE_STORE = None


def safe_text(text):
    global _SAFE_STORE
    if _SAFE_STORE is None: _SAFE_STORE = ledger_module().store
    return _SAFE_STORE.redact(text)[0]


def parse_ts(s):
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t


def update_ledger():
    if os.environ.get("AGENT_MEMORY_COLLECT") == "0":
        return
    for script in ("user_ledger.py", "reply_ledger.py"):
        try:
            subprocess.run([sys.executable, str(HERE.parent / "agent-sync" / script), "update"],
                           cwd=str(ROOT), capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            pass


def reply_rows():
    """Agent 回复账本（memory/AGENT-REPLIES.jsonl）：[(时间, 来源, 文本)]，按时间排序。"""
    out = []
    try:
        for r in ledger_module().store.iter_records(ROOT / 'memory/AGENT-REPLIES.jsonl'):
            try:
                out.append((parse_ts(r["ts"]), r.get("src", "?"), safe_text(r.get("text", ""))))
            except (ValueError, KeyError):
                continue
    except OSError:
        pass
    out.sort(key=lambda x: x[0])
    return out


def last_user_full():
    """user 最近一句真实原话（带会话标识 sid，旧记录没有则为空）。"""
    best = None
    try:
        for r in ledger_records():
            try:
                if is_real_user_text(r.get("text", "")):
                    t = parse_ts(r["ts"])
                    if best is None or t >= best[0]:
                        best = (t, r.get("src", "?"), r.get("text", ""), r.get("sid"))
            except (ValueError, KeyError):
                continue
    except OSError:
        pass
    return best


def reply_same_session(ts, sid, window_h=12, src=None, source_file=None):
    """同一会话里、ts 之前最近的一条回复（短句“好”“按你说的做”回应的就是它）。"""
    best = None
    try:
        for r in ledger_module().store.iter_records(ROOT / 'memory/AGENT-REPLIES.jsonl'):
            try:
                if sid and r.get("sid") == sid and (src is None or r.get("src") == src) and (source_file is None or r.get("f") == source_file):
                    t = parse_ts(r["ts"])
                    if t < ts and ts - t < dt.timedelta(hours=window_h) and (best is None or t >= best[0]):
                        best = (t, r.get("src", "?"), safe_text(r.get("text", "")))
            except (ValueError, KeyError):
                continue
    except OSError:
        pass
    return best


def reply_for_record(record):
    """Never infer a binding instruction's context from another window's timestamp."""
    if not record.get("sid"):
        return None
    return reply_same_session(parse_ts(record["ts"]), record["sid"], src=record.get("src"), source_file=record.get("f"))


def task_memory_module():
    spec=importlib.util.spec_from_file_location('guard_task_memory',HERE.parent/'agent-sync/task_memory.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def reply_before(ts, src, replies, window_h=12):
    best = None
    for t, s, text in replies:
        if t >= ts:
            break
        if s == src and ts - t < dt.timedelta(hours=window_h):
            best = (t, s, text)
    return best


def is_real_user_text(text):
    t = text.strip()
    return bool(t) and not t.startswith(("<bash-", "<local-command", "<command-", "<task-notification"))


# ---------- lint ----------
def lint(roles=None):
    roles = roles or load_roles()
    out = []
    rows = [r for r in ledger_rows() if is_real_user_text(r[2])]
    last_user = rows[-1][0] if rows else None
    # L1 共享状态过期
    cur = ROOT / "memory" / "AGENT-CURRENT.json"
    try:
        d = json.loads(cur.read_text(encoding="utf-8"))
        upd = parse_ts(d["updated_at"])
        if last_user and (last_user - upd) > dt.timedelta(hours=48):
            out.append(f"L1 共享状态过期：memory/AGENT-CURRENT.json 更新于 {upd.astimezone(VN):%m-%d %H:%M}，user 之后还有新原话（最近 {last_user.astimezone(VN):%m-%d %H:%M}）")
        plan = d.get("current_plan")
        if plan and not (ROOT / plan).exists():
            out.append(f"L1 current_plan 指向的文件不存在：{plan}")
    except (OSError, ValueError, KeyError) as exc:
        out.append(f"L1 memory/AGENT-CURRENT.json 不可读：{exc}")
    # L2-L4 逐项目
    for proj in roles.get("lint_projects", []):
        pdir = ROOT / proj
        ac = pdir / "ACTIVE-CONTEXT.md"
        if ac.exists():
            text = ac.read_text(encoding="utf-8", errors="replace")
            size, marks = len(text.encode()), len(re.findall(r"【(?:2026|\d\d[:：])", text))
            if size > 6000 or marks > 6:
                out.append(f"L2 摘要成流水账：{proj}/ACTIVE-CONTEXT.md {size}字节、{marks}个带时间的段落（上限6000字节/6段；应备份后改写为当前有效内容）")
        for f in sorted(pdir.glob("*.md")):
            if not (f.name.startswith(("ACTIVE-CONTEXT", "HANDOFF", "PLAN"))):
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            mtime = dt.datetime.fromtimestamp(f.stat().st_mtime, VN)
            bad = []
            # 只查“记录时间”（【…】段落头、#标题行），正文里提到的未来计划时间不算
            heads = "\n".join(re.findall(r"【[^】]*】|^#.*$", text, re.M))
            for m in STAMP.finditer(heads):
                hh, mm = int(m.group(2)), m.group(3)
                mm = 0 if "x" in mm else int(mm)
                try:
                    t = dt.datetime.fromisoformat(m.group(1)).replace(hour=hh, minute=mm, tzinfo=VN)
                except ValueError:
                    continue
                if t > mtime + dt.timedelta(minutes=10):
                    bad.append(m.group(0))
            if bad:
                out.append(f"L3 时间戳晚于文件实际写入时间（{mtime:%m-%d %H:%M}）：{proj}/{f.name} -> {', '.join(sorted(set(bad))[:3])}")
        live = [f.name for f in sorted(pdir.glob("HANDOFF*.md"))
                if "SUPERSEDED" not in f.read_text(encoding="utf-8", errors="replace")[:300]]
        if len(live) > 1:
            out.append(f"L4 多份交接同时有效：{proj}/ {', '.join(live)}（旧的应在开头标 SUPERSEDED）")
    # L5 接续检查
    try:
        lc = json.loads((ROOT / "memory" / "LAST-CHECK.json").read_text(encoding="utf-8"))
        if lc.get("ok") is False:
            out.append(f"L5 最近一次接续检查未通过（{lc.get('phase')}）：{'; '.join(lc.get('errors', []))[:160]}")
    except (OSError, ValueError):
        pass
    return out


# ---------- 简报 ----------
def deadlines():
    items = {}
    try:
        for line in (ROOT / "memory" / "ITEMS.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("id"):
                items.setdefault(r["id"], {}).update(r)
    except OSError:
        return []
    out, t0 = [], now()
    for r in items.values():
        try:
            due = parse_ts(r["due"])
        except (KeyError, ValueError):
            continue
        if r.get("op") == "remove" or due < t0 or due > t0 + dt.timedelta(days=30):
            continue
        out.append((due, f"{due.astimezone(VN):%m-%d %H:%M} {r.get('title', r['id'])}［{r.get('status', '?')}］"))
    return [s for _, s in sorted(out)]


def brief(agent, roles=None):
    roles = roles or load_roles()
    write_effective()
    role = roles.get(agent, {})
    lines = [f"[本机协作简报｜程序生成 {now():%Y-%m-%d %H:%M} local time｜你是 {agent}]",
             f"默认分工：{role.get('duty', '未登记')}（分工是默认，不是禁令）"]
    if roles.get("boundaries"):
        lines.append("边界：" + "；".join(f"{i+1}){b}" for i, b in enumerate(roles["boundaries"])))
    try:
        cur = json.loads((ROOT / "memory" / "AGENT-CURRENT.json").read_text(encoding="utf-8"))
        if cur.get("current_plan"):
            lines.append("当前方案（先读）：" + cur["current_plan"])
    except (OSError, ValueError):
        pass
    rows = [r for r in ledger_rows() if is_real_user_text(r[2])][-4:]
    if rows:
        lines.append("user 最近原话（含对另一方说的）：")
        for t, src, text in rows:
            lines.append(f"  {t.astimezone(VN):%m-%d %H:%M} 对{src}：{' '.join(text.split())[:70]}")
        lu = last_user_full()
        last_t, last_src, _ = rows[-1]
        records = [r for r in ledger_records() if is_real_user_text(r.get("text", ""))]
        prev, how = (reply_for_record(records[-1]) if records else None), "同一会话"
        if not prev:
            lines.append("  └ 未找到可核实的同一会话回复；请回原件，不按邻近时间猜指代。")
        if prev:
            lines.append(f"  └ 最后一句之前 {prev[1]} 的回复（{how}，{prev[0].astimezone(VN):%H:%M}，节选；全文：python3 tools/agent-sync/user_ledger.py show <原话UTC时间前缀>）：{' '.join(prev[2].split())[:260]}")
    e = effective_data()
    recent = [d for d in e["decisions"] if d.get("quote_ts")][-8:]
    if recent:
        lines.append("近期仍有效的user决定（带原话定位，节选）：")
        lines += [f"  【{d['id']}】{d.get('statement', '')[:95]}（原话 {d['quote_ts']}）" for d in recent]
    lines.append(f"现行有效视图：memory/EFFECTIVE.md（程序生成）：{len(e['decisions'])}条已记录决定、{len(e['superseded'])}条已被取代、{len(e['paused'])}个暂停、{len(e['blocked'])}个受阻项目；原话优先，回源用 user_ledger.py show。")
    for h in action_holds():
        lines.append(f"任务停止：{h['task']} / {h['scope']}（原话 {h['quote_ts']}；范围解读：{h['reason']}）")
    if (ROOT/'memory/PROJECTS.json').exists():
        try:
            context=task_memory_module().recall(ROOT,limit=3,budget=8000)
            lines.append(f"任务记忆：{context['task'] or '?'} / {context['project'] or '?'}；历史检索仅为线索，不能替代当前决定。")
            for row in context['matches']:
                lines.append(f"  [{row['role']} {row['src']} {row['ts']}] {row['snippet'][:130]}（回源id：{row['id']}；task_memory.py source --id可核原件）")
            lines.append('完整任务上下文：python3 tools/agent-sync/task_memory.py --root '+str(ROOT)+' recall')
        except (OSError,ValueError,KeyError,TypeError) as exc:
            lines.append('任务检索未完成：'+type(exc).__name__+'；请核当前项目后显式recall，不猜历史。')
    dl = deadlines()
    if dl:
        lines.append("30天内截止：" + "；".join(dl[:6]))
    problems = lint(roles)
    lines.append(f"状态检查：{len(problems)} 项问题" + ("" if problems else "（无）"))
    lines += ["  " + p[:170] for p in problems[:5]]
    dc = sorted((ROOT / "memory" / "daily-check").glob("2026-*.md")) if (ROOT / "memory" / "daily-check").is_dir() else []
    if dc:
        m = re.search(r"^不一致：\s*(\d+)", dc[-1].read_text(encoding="utf-8", errors="replace"), re.M)
        lines.append(f"每日内容核对（{dc[-1].stem}）：" + (f"{m.group(1)} 处记录与user原话不一致，见 memory/daily-check/{dc[-1].name}" if m else "未得到结果，见该文件"))
    lines.append("写记录用的时间一律取自：python3 tools/agent-guard/guard.py now")
    return "\n".join(lines)


# ---------- 现行有效视图（程序生成，不手改；数据全部来自现有记录） ----------
def effective_data():
    """从 memory/STATE.json 的快照、AGENT-CURRENT.json、截止登记汇出“现在仍有效”的内容。
    决定可带可选字段：quote_ts（user原话的UTC时间前缀，user_ledger.py show 取原文）、supersedes（被它取代的决定id）。"""
    out = {"rev": None, "decisions": [], "superseded": [], "paused": [], "blocked": [], "active": [], "goal": None, "plan": None}
    try:
        st = json.loads((ROOT / "memory" / "STATE.json").read_text(encoding="utf-8"))
        snap = st.get("snapshot") or {}
        out["rev"] = st.get("revision")
    except (OSError, ValueError):
        snap = {}
    decisions = snap.get("user_decisions") or []
    replaced = {}
    for d in decisions:
        for old in d.get("supersedes") or []:
            replaced[old] = d.get("id")
    for d in decisions:
        (out["superseded"] if d.get("id") in replaced else out["decisions"]).append(dict(d, replaced_by=replaced.get(d.get("id"))))
    snapshot_projects = snap.get("projects") or {}
    try:
        index = json.loads((ROOT / "memory/PROJECTS.json").read_text())["projects"]
    except (OSError, ValueError, KeyError):
        index = {}
    mapped = set()
    for name, p in index.items():
        key = p.get("snapshot_id", name)
        row = dict(p, name=name, state_source="PROJECTS index; no detailed snapshot")
        if key in snapshot_projects:
            row.update(snapshot_projects[key]); mapped.add(key); row["state_source"] = "STATE snapshot"
        row.setdefault("evidence", [p["context"]] if p.get("context") else [])
        bucket = "paused" if row.get("status") == "PAUSED" else "blocked" if row.get("status") == "BLOCKED" else "active"
        out[bucket].append(row)
    for name, p in snapshot_projects.items():
        if name in mapped: continue
        row = dict(p, name=name, state_source="STATE snapshot; not in project index")
        bucket = "paused" if p.get("status") == "PAUSED" else "blocked" if p.get("status") == "BLOCKED" else "active"
        out[bucket].append(row)
    try:
        cur = json.loads((ROOT / "memory" / "AGENT-CURRENT.json").read_text(encoding="utf-8"))
        out["goal"], out["plan"] = cur.get("current_goal"), cur.get("current_plan")
    except (OSError, ValueError):
        pass
    return out


def render_effective():
    e = effective_data()
    L = [f"# 现行有效状态（程序生成 {now():%Y-%m-%d %H:%M} local time，来源：memory/STATE.json 快照 r{e['rev']}、AGENT-CURRENT.json、截止登记。不要手改，改源记录）", ""]
    if e["goal"]:
        L += ["## 当前目标与方案", e["goal"], f"方案：{e['plan']}" if e["plan"] else "", ""]
    L += [f"## 仍有效的 user 决定（{len(e['decisions'])} 条）",
          "带「原话」的可用 `python3 tools/agent-sync/user_ledger.py show <UTC时间前缀>` 取原文和它前一条回复；标「无原话定位」的是旧记录，只有来源文件。", ""]
    for d in e["decisions"]:
        q = f"原话 {d['quote_ts']}" if d.get("quote_ts") else "无原话定位"
        L.append(f"- 【{d.get('id')}】{d.get('statement')} ｜来源 {d.get('source')} ｜{q}")
    if e["superseded"]:
        L += ["", "## 已被取代的决定（保留备查，不再当现行）"]
        L += [f"- 【{d.get('id')}】{d.get('statement')} ｜被【{d['replaced_by']}】取代" for d in e["superseded"]]
    L += ["", f"## 用户暂停的项目（{len(e['paused'])}）", "暂停的项目不自动恢复，需 user 明确说恢复。"]
    ev = lambda p: ("｜资料：" + "、".join((p.get("evidence") or [])[:3])) if p.get("evidence") else ""
    L += [f"- {p['name']}（{p.get('status')}）：{p.get('boundary') or ''}{ev(p)}" for p in e["paused"]]
    L += ["", f"## 受阻的项目（{len(e['blocked'])}）", "受阻表示有待解决的条件，不自动等于用户暂停；按项目授权与阻碍安排后续。"]
    L += [f"- {p['name']}（BLOCKED）：{p.get('next_step') or p.get('result') or ''}{ev(p)}" for p in e["blocked"]]
    L += ["", f"## 其它项目记录（{len(e['active'])}）"]
    L += [f"- {p['name']}（{p.get('status', 'UNKNOWN')}；{p['state_source']}）：{(p.get('next_step') or '')[:110]}{ev(p)}" for p in e["active"]]
    dl = deadlines()
    if dl:
        L += ["", "## 30天内截止"] + [f"- {x}" for x in dl]
    L += ["", "## 说明", "来源于快照的记录只在 Agent 提交快照时更新；user 刚说过、还没进快照的话，以原话库为准（`user_ledger.py since 3`）。这份视图不判断语义是否过时，只做：保留来源、替代关系、暂停标记。"]
    return "\n".join(x for x in L if x is not None) + "\n"


def write_effective():
    """Refresh on read/session start and after a continuity commit; atomic replacement."""
    try:
        import hashlib, tempfile
        names = ["STATE.json", "AGENT-CURRENT.json", "PROJECTS.json", "ITEMS.jsonl", "ACTION-STATE.jsonl"]
        fingerprint = {n:hashlib.sha256((ROOT / 'memory' / n).read_bytes()).hexdigest() for n in names if (ROOT/'memory'/n).exists()}
        body = render_effective() + "\n<!-- source-sha256: " + json.dumps(fingerprint, sort_keys=True) + " -->\n"
        target = ROOT / "memory/EFFECTIVE.md"
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as fh:
            temp = Path(fh.name); fh.write(body)
        os.replace(temp, target)
        return True
    except OSError as exc:
        print(f"effective view refresh failed: {exc}", file=sys.stderr)
        return False


def action_records():
    path = ROOT / "memory/ACTION-STATE.jsonl"
    if not path.exists(): return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def action_holds():
    """Explicit task state only. Models interpret scope; unrelated utterances cannot clear it."""
    latest = {}
    for record in action_records():
        if not isinstance(record, dict) or record.get("state") not in ("held", "released") or not all(isinstance(record.get(k), str) and record[k].strip() for k in ("task", "scope", "quote_ts", "reason")):
            raise ValueError("invalid action-state record; inspect evidence")
        parse_ts(record['quote_ts'])
        latest[(record["task"], record["scope"])] = record
    return [r for r in latest.values() if r["state"] == "held"]


def record_action(task, scope, state, quote_ts, actor, reason):
    """Program-only append with verified raw evidence; this does not understand or grant authorization."""
    import fcntl
    if state not in ("held", "released") or not task.strip() or not reason.strip() or not actor.strip(): raise ValueError("invalid action transition")
    matches = [r for r in ledger_records() if r.get("ts") == quote_ts]
    if len(matches) != 1: raise ValueError("quote must identify exactly one user message")
    ledger_module().read_original(matches[0], context=False)
    r = matches[0]
    event = {"recorded_at":now().isoformat(), "task":task, "scope":scope, "state":state,
             "quote_ts":quote_ts, "actor":actor, "reason":reason,
             "source":{k:r.get(k) for k in ("src", "sid", "f", "off")}}
    with (ROOT / "memory/ACTION-STATE.jsonl").open("a", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        prior = [x for x in action_records() if x['task'] == task and x['scope'] == scope]
        if prior and parse_ts(quote_ts) <= parse_ts(prior[-1]['quote_ts']):
            raise ValueError("action transition requires a newer user message")
        if state == 'released' and (not prior or prior[-1]['state'] != 'held'):
            raise ValueError("no held task to release")
        fh.write(json.dumps(event, ensure_ascii=False) + "\n"); fh.flush(); os.fsync(fh.fileno())
    return event


# ---------- 钩子 ----------
def deny(reason):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": "[本机守卫] " + reason}}


def pre_tool_use(agent, payload, roles=None):
    roles = roles or load_roles()
    tool = payload.get("tool_name", "")
    ti = payload.get("tool_input") or {}
    cwd = payload.get("cwd")
    targets = []
    if tool in WRITE_TOOLS:
        targets = [str(ti.get("file_path") or ti.get("notebook_path") or "")]
    elif tool == "apply_patch" or (tool in ("shell", "Bash") and "*** Begin Patch" in str(ti.get("command", ""))):
        patch = ti.get("command") or ti.get("input") or ti.get("patch") or ""
        if isinstance(patch, list):
            patch = "\n".join(map(str, patch))
        targets = [t.strip() for t in PATCH_PATHS.findall(str(patch))]
    for t in filter(None, targets):
        why = write_verdict(agent, [rel(t, cwd), rel_real(t, cwd)], roles)
        if why:
            return deny(why)
    if tool == "Bash":
        m = re.search(roles.get("paste_pattern", PASTE.pattern), str(ti.get("command", "")))
        if m:
            # Narrow fail-closed exception: a covered outward operation cannot
            # treat an unreadable/invalid stop ledger as an empty list of holds.
            try:
                holds = [h for h in action_holds() if h["scope"] == "browser-paste"]
            except Exception as exc:
                return deny("停止状态不可读取或不完整（" + type(exc).__name__ + "）；请检查 memory/ACTION-STATE.jsonl 并从证据修复，禁止据此视为已恢复。")
            f = Path(m.group(1).strip("\"'"))
            if not f.is_absolute():
                f = Path(cwd or os.getcwd()) / f
            update_ledger()
            rows = [r for r in ledger_rows() if is_real_user_text(r[2])]
            last = rows[-1] if rows else None
            task = payload.get("task_id") or os.environ.get("AGENT_TASK_ID")
            if holds and not task:
                return deny("存在已记录的停止任务；为本次操作提供 task_id/AGENT_TASK_ID，核对作用范围，不能靠最后一句话解除停止。")
            for h in holds:
                if h["task"] == task:
                    return deny(f"任务 {task} 持续停止（原话 {h['quote_ts']}）；明确恢复后由 action-state 记录，不自动解除。")
            log_outward(agent, f, last, task)
    return None


def log_outward(agent, f, last, task=None):
    """对外粘贴留一条可核对的记录：谁、何时、什么内容（哈希+预览）、当时user最后一句话是什么。出错不影响放行。"""
    try:
        if not f.exists():
            return
        data = f.read_bytes()
        text = data.decode("utf-8", "replace")
        if len(text.strip()) < 60:   # 短文本多半是网址或搜索词，不记
            return
        import hashlib
        rec = {"kind":"paste_intent", "result":"not_observed", "task":task,
               "ts": now().isoformat(), "agent": agent, "file": str(f), "chars": len(text), "sha256": hashlib.sha256(data).hexdigest()[:16],
               "preview": " ".join(safe_text(text).split())[:120], "last_user_ts": last[0].astimezone(VN).isoformat() if last else None,
               "last_user_text": " ".join(safe_text(last[2]).split())[:200] if last else None}
        with open(ROOT / "memory" / "outward-log.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


CHECKPOINT_MIN = 30


def project_dir(ctx):
    """Resolve nested agent context paths through the project index, longest root first."""
    try:
        entries = json.loads((ROOT / "memory/PROJECTS.json").read_text())["projects"].values()
        candidates = [(ROOT / p["root"]).resolve() for p in entries if p.get("root")]
        candidates = [p for p in candidates if ctx.resolve().is_relative_to(p) and p.is_relative_to(ROOT.resolve())]
        if candidates: return max(candidates, key=lambda p: len(p.parts))
    except (OSError, ValueError, KeyError):
        pass
    # Legacy project-local layouts without an index, bounded by workspace.
    parent = ctx.parent
    for p in (parent, *parent.parents):
        if not p.is_relative_to(ROOT) or p == ROOT: break
        if (p / "AGENTS.md").exists() or (p.parent.name in ("projects", "reports", "designs")): return p
    return parent


def stop_check(agent, payload):
    """自动收尾：本轮改了工作区文件、而项目摘要超过 CHECKPOINT_MIN 分钟没更新时，不让本轮结束，要求先落盘。
    user 不需要说“收尾”。Write/Edit 的改动从会话记录识别；命令行写的文件按修改时间在 tools/ 与当前项目目录内补查（别的目录里用命令行写的仍识别不到）。"""
    update_ledger()
    if payload.get("stop_hook_active") or agent != "claude":
        return None
    tp = payload.get("transcript_path")
    if not tp or not os.path.exists(tp):
        return None
    with open(tp, "rb") as fh:
        off = max(0, os.path.getsize(tp) - 3_000_000)
        fh.seek(off)
        lines = fh.read().decode("utf-8", "replace").splitlines()[1 if off else 0:]   # 从中间读起时首行不完整，丢弃
    wrote, touched_ctx, turn_start = [], False, None
    for line in reversed(lines):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("isSidechain"):
            continue
        c = (r.get("message") or {}).get("content")
        if r.get("type") == "user" and not r.get("isMeta") and (isinstance(c, str) or (
                isinstance(c, list) and not any(isinstance(x, dict) and x.get("type") == "tool_result" for x in c))):
            try:
                turn_start = parse_ts(r["timestamp"]).timestamp()
            except (KeyError, ValueError):
                pass
            break   # 到本轮用户消息为止
        if r.get("type") == "assistant" and isinstance(c, list):
            for x in c:
                if isinstance(x, dict) and x.get("type") == "tool_use" and x.get("name") in WRITE_TOOLS:
                    rp = rel(str((x.get("input") or {}).get("file_path") or ""), payload.get("cwd"))
                    if rp and rp.split("/")[0] in ("projects", "tools", "reports", "designs"):
                        if rp.endswith("ACTIVE-CONTEXT.md"):
                            touched_ctx = True
                        else:
                            wrote.append(rp)
    try:
        ctx = ROOT / json.loads((ROOT / "memory" / "AGENT-CURRENT.json").read_text(encoding="utf-8"))["current_project"]
        # current_project 可能指向 codex/ 里的摘要（Codex 改过）；项目根目录的 ACTIVE-CONTEXT.md 也算“摘要已更新”
        pdir = project_dir(ctx)
        fresh = max(f.stat().st_mtime for f in (ctx, pdir / "ACTIVE-CONTEXT.md") if f.is_file())
        age_min = (dt.datetime.now().timestamp() - fresh) / 60
    except (OSError, ValueError, KeyError):
        return None
    if not touched_ctx and turn_start:
        # 命令行（Bash）写的文件工具记录里看不到：按修改时间补查 tools/ 与当前项目目录
        wrote += changed_since(turn_start, [ROOT / "tools", pdir])
    if not wrote or touched_ctx:
        return None
    if age_min < CHECKPOINT_MIN:
        return None
    return {"decision": "block", "reason": "[本机守卫·自动收尾] 本轮改了 " + "、".join(sorted(set(wrote))[:4])
            + f" 等文件，但项目摘要已 {int(age_min)} 分钟没更新。结束本轮前请：1) 把 user 本轮的决定（引用原话）、结果、停点和下一步写进对应项目的 ACTIVE-CONTEXT.md（改写，不追加流水）；"
              "2) 时间用 guard.py now；3) 提交快照并运行 continuity.py finish。做完再给 user 最终答复，不必向 user 提及本提示。"}


SKIP_DIRS = {"__pycache__", "node_modules", ".git", "results", "codex", "logs", "eval-results", ".aal"}


def changed_since(ts, dirs, cap=20000):
    """dirs 下修改时间晚于 ts 的文件（相对路径）；跳过缓存/结果/Codex目录与摘要本身。"""
    out, seen = [], 0
    for d in dirs:
        for base, subdirs, names in os.walk(d):
            subdirs[:] = [s for s in subdirs if s not in SKIP_DIRS]
            for n in names:
                seen += 1
                if seen > cap:
                    return out
                if n == "ACTIVE-CONTEXT.md" or n.endswith((".pyc", ".lock", ".log")):
                    continue
                f = os.path.join(base, n)
                try:
                    if os.path.getmtime(f) > ts:
                        r = rel(f)
                        if r:
                            out.append(r)
                except OSError:
                    continue
    return out


def spawn_daily_check():
    """当天第一次开工时在后台跑一次内容核对（每天最多1次模型调用）；结果进下一次简报。"""
    if os.environ.get("AGENT_GUARD_NO_DAILY") or (ROOT / "memory" / "daily-check" / f"{now():%Y-%m-%d}.md").exists():
        return
    subprocess.Popen([sys.executable, str(HERE / "daily_check.py")], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, env=dict(os.environ, AGENT_GUARD_NO_DAILY="1"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("now")
    b = sub.add_parser("brief"); b.add_argument("--agent", required=True)
    sub.add_parser("lint")
    sub.add_parser("effective")
    state = sub.add_parser("action-state", help="Record an interpreted task hold/release with verified user evidence")
    state.add_argument("state", choices=["held", "released"])
    state.add_argument("--task", required=True); state.add_argument("--scope", choices=["browser-paste"], required=True)
    state.add_argument("--quote", required=True); state.add_argument("--actor", required=True); state.add_argument("--reason", required=True)
    h = sub.add_parser("hook"); h.add_argument("event", choices=["session-start", "pre-tool-use", "stop"]); h.add_argument("--agent", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "now":
        print(now().strftime("%Y-%m-%d %H:%M local time"))
    elif a.cmd == "brief":
        update_ledger(); print(brief(a.agent))
    elif a.cmd == "effective":
        if not write_effective(): return 1
        print((ROOT / "memory/EFFECTIVE.md").read_text())
    elif a.cmd == "action-state":
        print(json.dumps(record_action(a.task, a.scope, a.state, a.quote, a.actor, a.reason), ensure_ascii=False))
        write_effective()
    elif a.cmd == "lint":
        probs = lint()
        print("\n".join(probs) if probs else "无问题")
        return 1 if probs else 0
    else:
        if os.environ.get("AGENT_GUARD_OFF") == "1":   # 仅供对照测试：子进程里关掉守卫，不影响其它会话
            return 0
        try:
            payload = json.load(sys.stdin)
            if a.event == "session-start":
                update_ledger()
                write_effective()
                out = {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": brief(a.agent)}}
                spawn_daily_check()
            elif a.event == "stop":
                out = stop_check(a.agent, payload)
            else:
                out = pre_tool_use(a.agent, payload)
            if out:
                print(json.dumps(out, ensure_ascii=False))
        except Exception as exc:  # fail-open，留痕
            print(f"agent-guard error (allowing): {exc!r}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

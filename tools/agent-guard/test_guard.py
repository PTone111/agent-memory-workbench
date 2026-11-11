import datetime as dt
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

import guard

ROLES = json.loads((Path(__file__).parent / "roles.json").read_text(encoding="utf-8"))
ROLES = dict(ROLES, paste_pattern=guard.PASTE.pattern)  # local browser wrapper fixture, independent of deployed adapter


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "memory").mkdir()
        (self.root / "projects/p/codex").mkdir(parents=True)
        self._old = guard.ROOT
        self._old_update = guard.update_ledger
        guard.ROOT = self.root
        guard.update_ledger = lambda: None

    def tearDown(self):
        guard.ROOT = self._old
        guard.update_ledger = self._old_update
        self.tmp.cleanup()

    def say(self, text, ago_s=0, src="claude"):
        t = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=ago_s)
        with open(self.root / "memory/USER-LEDGER.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": t.isoformat(), "src": src, "text": text}, ensure_ascii=False) + "\n")

    def p(self, r):
        return str(self.root / r)


class Boundaries(Base):
    """只保护程序写的原始记录；其余文件不按模型名限制。符号链接按真实路径判断。"""
    def patch(self, rel):
        return {"tool_name": "apply_patch", "tool_input": {"command": f"*** Begin Patch\n*** Update File: {self.p(rel)}\n@@\n+x\n*** End Patch"}}

    def test_either_agent_can_edit_product_code_and_any_project_dir(self):
        for agent in ("claude", "codex"):
            for r in ("projects/p/app.py", "projects/p/codex/REVIEW.md", "tools/agent-guard/guard.py", "memory/AGENT-CURRENT.json"):
                self.assertIsNone(guard.pre_tool_use(agent, self.patch(r), ROLES), (agent, r))
                self.assertIsNone(guard.pre_tool_use(agent, {"tool_name": "Write", "tool_input": {"file_path": self.p(r)}}, ROLES), (agent, r))

    def test_raw_records_protected_for_both_agents(self):
        for agent in ("claude", "codex"):
            for r in ("memory/USER-LEDGER.jsonl", "memory/AGENT-REPLIES.jsonl", "memory/outward-log.jsonl"):
                self.assertIsNotNone(guard.pre_tool_use(agent, self.patch(r), ROLES), (agent, r))
                self.assertIsNotNone(guard.pre_tool_use(agent, {"tool_name": "Edit", "tool_input": {"file_path": self.p(r)}}, ROLES), (agent, r))

    def test_relative_path_uses_cwd(self):
        out = guard.pre_tool_use("codex", {"tool_name": "Write", "cwd": self.p("memory"), "tool_input": {"file_path": "USER-LEDGER.jsonl"}}, ROLES)
        self.assertIsNotNone(out)

    def test_symlink_into_protected_file_is_denied_by_real_path(self):
        (self.root / "memory/USER-LEDGER.jsonl").write_text("")
        link = self.root / "projects/p/codex/shortcut.jsonl"
        os.symlink(self.root / "memory/USER-LEDGER.jsonl", link)
        out = guard.pre_tool_use("codex", {"tool_name": "Write", "tool_input": {"file_path": str(link)}}, ROLES)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_symlinked_directory_into_protected_dir_is_denied_even_for_new_file(self):
        os.symlink(self.root / "memory", self.root / "projects/p/codex/memlink")
        out = guard.pre_tool_use("claude", {"tool_name": "Write", "tool_input": {"file_path": self.p("projects/p/codex/memlink/AGENT-REPLIES.jsonl")}}, ROLES)
        self.assertIsNotNone(out)

    def test_symlink_to_ordinary_file_is_fine(self):
        (self.root / "projects/p/app.py").write_text("x")
        link = self.root / "projects/p/codex/alias.py"
        os.symlink(self.root / "projects/p/app.py", link)
        self.assertIsNone(guard.pre_tool_use("codex", {"tool_name": "Write", "tool_input": {"file_path": str(link)}}, ROLES))

    def test_outside_workspace_untouched(self):
        self.assertIsNone(guard.pre_tool_use("claude", {"tool_name": "Edit", "tool_input": {"file_path": "/tmp/elsewhere/x.txt"}}, ROLES))


class HoldGate(Base):
    """Task state persists; natural-language interpretation belongs to the agent, not a keyword regex."""
    LONG = "这是一段要发到社交平台上的正文，长度足够，用来测试对外动作日志是否会记录这条内容。" * 2

    def cmd(self, f):
        return {"task_id":"post-A", "tool_name": "Bash", "tool_input": {"command": f"python3 /workspace/demo/tools/browser/daily_firefox_ui.py paste-file {f}"}}

    def state(self, value="held"):
        p = self.root / "memory/ACTION-STATE.jsonl"
        with p.open("a") as fh:
            fh.write(json.dumps({"task":"post-A", "scope":"browser-paste", "state":value,
                                 "quote_ts":"2026-11-10T00:00:00Z", "reason":"user stopped this task"}) + "\n")

    def draft(self, text=None):
        f = self.root / "POST.txt"; f.write_text(text or self.LONG); return f

    def denied(self, out):
        return bool(out) and out["hookSpecificOutput"]["permissionDecision"] == "deny"

    def test_negated_direct_post_is_held(self):
        self.say("不要直接发，先给我看草稿", ago_s=30)
        self.state()
        self.assertTrue(self.denied(guard.pre_tool_use("claude", self.cmd(self.draft()), ROLES)))

    def test_stop_persists_across_unrelated_message_until_explicit_recorded_release(self):
        self.say("停下", ago_s=300)
        self.state()
        f = self.draft()
        self.assertTrue(self.denied(guard.pre_tool_use("codex", self.cmd(f), ROLES)))
        self.say("现在几点？", ago_s=20)
        self.assertTrue(self.denied(guard.pre_tool_use("codex", self.cmd(f), ROLES)))
        self.say("继续，可以发了", ago_s=5)
        self.state("released")
        self.assertFalse(self.denied(guard.pre_tool_use("codex", self.cmd(f), ROLES)))

    def test_explicit_authorization_is_not_blocked(self):
        self.say("想好文案接续发布就行了", ago_s=30)
        self.assertFalse(self.denied(guard.pre_tool_use("codex", self.cmd(self.draft()), ROLES)))

    def test_new_draft_after_unrelated_message_is_not_guessed_about(self):
        self.say("今天几号？", ago_s=30)
        self.assertFalse(self.denied(guard.pre_tool_use("claude", self.cmd(self.draft()), ROLES)))

    def test_allowed_long_paste_is_logged_with_last_user_sentence(self):
        self.say("可以了直接发布", ago_s=30)
        guard.pre_tool_use("codex", self.cmd(self.draft()), ROLES)
        rec = json.loads((self.root / "memory/outward-log.jsonl").read_text().splitlines()[-1])
        self.assertEqual(rec["agent"], "codex"); self.assertIn("可以了直接发布", rec["last_user_text"]); self.assertEqual(len(rec["sha256"]), 16)
        self.assertEqual(rec["kind"], "paste_intent"); self.assertEqual(rec["result"], "not_observed")

    def test_negation_and_quotation_do_not_create_task_state(self):
        for text in ("不要先给我看，按已批准的文案直接发布", "你为什么说‘暂停’？按已批准的稿子直接发布"):
            self.say(text)
            self.assertIsNone(guard.pre_tool_use("codex", self.cmd(self.draft()), ROLES))

    def test_stop_does_not_expand_to_other_task_but_unknown_task_needs_context(self):
        self.state()
        payload = self.cmd(self.draft()); payload['task_id'] = 'post-B'
        self.assertIsNone(guard.pre_tool_use('codex', payload, ROLES))
        del payload['task_id']
        self.assertTrue(self.denied(guard.pre_tool_use('codex', payload, ROLES)))

    def test_short_paste_such_as_url_is_not_logged(self):
        self.say("看网页", ago_s=30)
        guard.pre_tool_use("claude", self.cmd(self.draft("https://example.com/a")), ROLES)
        self.assertFalse((self.root / "memory/outward-log.jsonl").exists())

    def test_other_browser_commands_untouched(self):
        self.say("停下", ago_s=30)
        self.assertIsNone(guard.pre_tool_use("claude", {"tool_name": "Bash", "tool_input": {"command": "python3 /workspace/demo/tools/browser/daily_firefox_ui.py status"}}, ROLES))


class Lint(Base):
    def roles(self):
        return dict(ROLES, lint_projects=["projects/p"])

    def test_stale_shared_state(self):
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=5)).isoformat()
        (self.root / "memory/AGENT-CURRENT.json").write_text(json.dumps({"updated_at": old}))
        self.say("新方向")
        self.assertTrue(any(x.startswith("L1") for x in guard.lint(self.roles())))

    def test_fresh_state_clean(self):
        (self.root / "memory/AGENT-CURRENT.json").write_text(json.dumps({"updated_at": dt.datetime.now(dt.timezone.utc).isoformat()}))
        self.say("新方向")
        (self.root / "projects/p/ACTIVE-CONTEXT.md").write_text("# 当前\n短摘要\n")
        self.assertEqual(guard.lint(self.roles()), [])

    def test_running_log_future_stamp_and_double_handoff(self):
        (self.root / "memory/AGENT-CURRENT.json").write_text(json.dumps({"updated_at": dt.datetime.now(dt.timezone.utc).isoformat()}))
        future = (guard.now() + dt.timedelta(hours=5)).strftime("%Y-%m-%d %H:xx")
        if not future.startswith("2026"):
            self.skipTest("stamp regex is 2026-only")
        (self.root / "projects/p/ACTIVE-CONTEXT.md").write_text("".join(f"【2026-11-0{i} 10:00】段\n" for i in range(1, 9)) + f"【{future} 指示】\n")
        (self.root / "projects/p/HANDOFF-1.md").write_text("a")
        (self.root / "projects/p/HANDOFF-2.md").write_text("b")
        kinds = {x[:2] for x in guard.lint(self.roles())}
        self.assertTrue({"L2", "L3", "L4"} <= kinds, kinds)

    def test_brief_contains_role_and_quotes(self):
        (self.root / "memory/AGENT-CURRENT.json").write_text(json.dumps({"updated_at": dt.datetime.now(dt.timezone.utc).isoformat()}))
        self.say("先商量再执行", src="codex")
        b = guard.brief("codex", self.roles())
        self.assertIn("默认分工", b); self.assertIn("边界", b); self.assertNotIn("不可写", b); self.assertIn("先商量再执行", b); self.assertIn("程序生成", b)


class StopHook(Base):
    def transcript(self, tools):
        tp = self.root / "t.jsonl"
        rows = [{"type": "user", "message": {"content": "旧的一轮"}},
                {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Write", "input": {"file_path": self.p("projects/p/old.py")}}]}},
                {"type": "user", "message": {"content": "做一下"}}]
        rows += [{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": n, "input": {"file_path": self.p(f)}}]}} for n, f in tools]
        rows.append({"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}})
        tp.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        return str(tp)

    def ctx(self, age_min):
        f = self.root / "projects/p/ACTIVE-CONTEXT.md"; f.write_text("x")
        old = time.time() - age_min * 60; os.utime(f, (old, old))
        (self.root / "memory/AGENT-CURRENT.json").write_text(json.dumps({"updated_at": dt.datetime.now(dt.timezone.utc).isoformat(), "current_project": "projects/p/ACTIVE-CONTEXT.md"}))

    def test_blocks_when_work_done_and_summary_stale(self):
        self.ctx(90)
        out = guard.stop_check("claude", {"transcript_path": self.transcript([("Edit", "projects/p/app.py")])})
        self.assertEqual(out["decision"], "block"); self.assertIn("app.py", out["reason"])

    def test_allows_when_summary_updated_this_turn_or_recent_or_no_writes(self):
        self.ctx(90)
        self.assertIsNone(guard.stop_check("claude", {"transcript_path": self.transcript([("Edit", "projects/p/app.py"), ("Write", "projects/p/ACTIVE-CONTEXT.md")])}))
        self.assertIsNone(guard.stop_check("claude", {"transcript_path": self.transcript([])}))   # 上一轮的写入不算
        self.ctx(5)
        self.assertIsNone(guard.stop_check("claude", {"transcript_path": self.transcript([("Edit", "projects/p/app.py")])}))

    def test_bash_written_file_detected_by_mtime(self):
        self.ctx(90)
        tp = self.root / "t2.jsonl"
        start = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=30)
        tp.write_text(json.dumps({"type": "user", "timestamp": start.isoformat(), "message": {"content": "用命令行生成文件"}}) + "\n"
                      + json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "echo x > gen.py"}}]}}) + "\n")
        self.assertIsNone(guard.stop_check("claude", {"transcript_path": str(tp)}))   # 还没有文件被改
        (self.root / "projects/p/gen.py").write_text("x")
        out = guard.stop_check("claude", {"transcript_path": str(tp)})
        self.assertEqual(out["decision"], "block"); self.assertIn("gen.py", out["reason"])
        (self.root / "projects/p/codex").mkdir(exist_ok=True); (self.root / "projects/p/gen.py").unlink()
        (self.root / "projects/p/codex/REVIEW.md").write_text("x")   # Codex 的文件不算
        self.assertIsNone(guard.stop_check("claude", {"transcript_path": str(tp)}))

    def test_project_root_summary_counts_when_current_project_points_into_codex_dir(self):
        (self.root / "projects/p/codex").mkdir(exist_ok=True)
        stale = self.root / "projects/p/codex/ACTIVE-CONTEXT.md"; stale.write_text("x")
        old = time.time() - 90 * 60; os.utime(stale, (old, old))
        (self.root / "projects/p/ACTIVE-CONTEXT.md").write_text("fresh")   # 刚更新的项目根摘要
        (self.root / "memory/AGENT-CURRENT.json").write_text(json.dumps({"updated_at": dt.datetime.now(dt.timezone.utc).isoformat(), "current_project": "projects/p/codex/ACTIVE-CONTEXT.md"}))
        self.assertIsNone(guard.stop_check("claude", {"transcript_path": self.transcript([("Edit", "projects/p/app.py")])}))

    def test_never_loops(self):
        self.ctx(90)
        self.assertIsNone(guard.stop_check("claude", {"stop_hook_active": True, "transcript_path": self.transcript([("Edit", "projects/p/app.py")])}))


class Replies(Base):
    def test_brief_shows_reply_before_last_quote(self):
        (self.root / "memory/AGENT-CURRENT.json").write_text(json.dumps({"updated_at": dt.datetime.now(dt.timezone.utc).isoformat()}))
        t = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5)
        (self.root / "memory/AGENT-REPLIES.jsonl").write_text(json.dumps({"ts": t.isoformat(), "src": "claude", "sid":"AAA", "text": "建议：缩小版对照实验"}, ensure_ascii=False) + "\n")
        self.say("按你的建议做")
        self.assertNotIn("缩小版对照实验", guard.brief("codex", dict(ROLES, lint_projects=[])))


class SameSessionPairing(Base):
    def test_short_reply_pairs_with_same_session_not_other_window(self):
        (self.root / "memory/AGENT-CURRENT.json").write_text(json.dumps({"updated_at": dt.datetime.now(dt.timezone.utc).isoformat()}))
        now = dt.datetime.now(dt.timezone.utc)
        rep = lambda sid, text, ago: json.dumps({"ts": (now - dt.timedelta(minutes=ago)).isoformat(), "src": "claude", "sid": sid, "text": text}, ensure_ascii=False)
        (self.root / "memory/AGENT-REPLIES.jsonl").write_text(rep("AAA", "窗口A里的建议：缩小版实验", 5) + "\n" + rep("BBB", "窗口B里的别的话题", 2) + "\n")
        with open(self.root / "memory/USER-LEDGER.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": now.isoformat(), "src": "claude", "sid": "AAA", "text": "好，按你说的做"}, ensure_ascii=False) + "\n")
        b = guard.brief("codex", dict(ROLES, lint_projects=[]))
        self.assertIn("窗口A里的建议", b); self.assertNotIn("窗口B", b); self.assertIn("同一会话", b)

    def test_old_lines_without_sid_do_not_guess_and_say_so(self):
        (self.root / "memory/AGENT-CURRENT.json").write_text(json.dumps({"updated_at": dt.datetime.now(dt.timezone.utc).isoformat()}))
        t = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=3)
        (self.root / "memory/AGENT-REPLIES.jsonl").write_text(json.dumps({"ts": t.isoformat(), "src": "claude", "text": "旧记录里的回复"}, ensure_ascii=False) + "\n")
        self.say("好")
        self.assertIn("不按邻近时间猜指代", guard.brief("codex", dict(ROLES, lint_projects=[])))


class EffectiveView(Base):
    def snap(self, decisions, projects=None):
        (self.root / "memory/STATE.json").write_text(json.dumps({"revision": 7, "snapshot": {"user_decisions": decisions, "projects": projects or {}}}, ensure_ascii=False))
        (self.root / "memory/AGENT-CURRENT.json").write_text(json.dumps({"updated_at": dt.datetime.now(dt.timezone.utc).isoformat(), "current_goal": "目标X", "current_plan": "p/PLAN.md"}))

    def test_superseded_decision_leaves_the_current_list_but_stays_auditable(self):
        self.snap([{"id": "old", "statement": "旧分工", "source": "a.md"},
                   {"id": "new", "statement": "新分工", "source": "b.md", "quote_ts": "2026-11-10T12:27", "supersedes": ["old"]}])
        e = guard.effective_data()
        self.assertEqual([d["id"] for d in e["decisions"]], ["new"]); self.assertEqual(e["superseded"][0]["replaced_by"], "new")
        md = guard.render_effective()
        self.assertIn("被【new】取代", md); self.assertIn("原话 2026-11-10T12:27", md);

    def test_old_decision_without_quote_is_flagged_not_hidden(self):
        self.snap([{"id": "x", "statement": "旧记录", "source": "a.md"}])
        self.assertIn("无原话定位", guard.render_effective())

    def test_paused_projects_listed_as_not_to_resume(self):
        self.snap([], {"p1": {"status": "PAUSED", "boundary": "暂停", "next_step": "待恢复"}, "p2": {"status": "NOT_RECHECKED", "next_step": "做X"}})
        e = guard.effective_data()
        self.assertEqual([p["name"] for p in e["paused"]], ["p1"]); self.assertEqual([p["name"] for p in e["active"]], ["p2"])

    def test_project_materials_are_listed_so_given_documents_can_be_found(self):
        self.snap([], {"p2": {"status": "NOT_RECHECKED", "next_step": "做X", "evidence": ["a/DIGEST.md", "b/PLAN.md"]}})
        self.assertIn("资料：a/DIGEST.md、b/PLAN.md", guard.render_effective())

    def test_brief_points_to_view_and_quotes_recent_decisions(self):
        self.snap([{"id": "new", "statement": "新分工：一方不可用时另一方接手", "source": "b.md", "quote_ts": "2026-11-10T12:27"}])
        self.say("好")
        b = guard.brief("claude", dict(ROLES, lint_projects=[]))
        self.assertIn("EFFECTIVE.md", b); self.assertIn("新分工", b); self.assertIn("原话 2026-11-10T12:27", b)


if __name__ == "__main__":
    unittest.main()

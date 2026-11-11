# Portfolio wording draft

## English

**Agent Memory Workbench — local memory and cross-agent handoff engineering**

Directed a personal engineering project with Claude Code and Codex to address failures observed during daily multi-agent development. Built and iterated a Python standard-library workflow for transcript-linked user/reply records, verified source readback, task-scoped stop state, generated decision/project views and revisioned checkpoints. Used independent agent review to find errors that passing unit tests had missed, then added synthetic regression and portable-installation tests.

The project demonstrates problem discovery, scope definition, evidence-based debugging, reproducible delivery and transparent use of AI coding collaborators. It does not claim a general solution to agent memory, model-training contributions, or measured superiority over established systems. Independent review status and reproducible test results are recorded in the repository.

## 中文

主导个人 Agent 长期记忆与跨 Agent 接续工程项目，从日常使用 Claude Code、Codex 时出现的真实问题出发，与两个 Agent 交替实现、复审。项目提供原话与回复记录、原件身份验证、按任务保存的停止状态、当前决定与项目视图、版本化接续快照，并用合成反例和独立审查纠正“测试通过但实际接续错误”的问题。

可展示能力：发现用户问题、明确范围、组织 Agent 协作、依据证据排错、制作可复现交付物。申请时填入最终仓库链接和当时真实验收状态；不写“已解决通用长期记忆”或未经比较的领先结论。

## Current evidence

The validation5 core received independent review within the team and passed 113 checks on each of Python 3.10, 3.11 and 3.12. A small synthetic evaluation of Claude and Gemini showed opposite primary-score directions and no consistent gain. The project demonstrates inspectable implementation and evidence-based iteration; real long-term benefit remains to be measured.

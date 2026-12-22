from __future__ import annotations

from harness.config import HarnessConfig
from harness.models import Plan, TaskStatus

STATUS_ICONS = {
    TaskStatus.PENDING: "[ ]",
    TaskStatus.IN_PROGRESS: "[~]",
    TaskStatus.DONE: "[x]",
    TaskStatus.FAILED: "[!]",
    TaskStatus.SUPERSEDED: "[-]",
}


class WorkspaceStore:
    """Хранит план на диске как Single Source of Truth (JSON + автогенерируемый Markdown)."""

    def __init__(self, config: HarnessConfig) -> None:
        self.config = config
        self.config.sandbox_root.mkdir(parents=True, exist_ok=True)
        self.config.state_dir.mkdir(parents=True, exist_ok=True)

    def reset_state(self) -> None:
        """Очищает артефакты предыдущего прогона перед новым запуском."""
        for path in (
            self.config.plan_json_path,
            self.config.plan_md_path,
            self.config.trace_path,
        ):
            if path.exists():
                path.unlink()

    def save_plan(self, plan: Plan) -> None:
        plan.touch()
        self.config.plan_json_path.write_text(
            plan.model_dump_json(indent=2),
            encoding="utf-8",
        )
        self.config.plan_md_path.write_text(
            self._render_markdown(plan),
            encoding="utf-8",
        )

    def load_plan(self) -> Plan | None:
        if not self.config.plan_json_path.exists():
            return None
        raw = self.config.plan_json_path.read_text(encoding="utf-8")
        return Plan.model_validate_json(raw)

    def _render_markdown(self, plan: Plan) -> str:
        lines: list[str] = [
            f"# Agent Plan (Revision v{plan.revision})",
            "",
            f"**Goal:** {plan.goal}",
            f"**Updated:** {plan.updated_at}",
            "",
            "## Tasks",
            "",
        ]

        for task in plan.tasks:
            icon = STATUS_ICONS.get(task.status, "[ ]")
            deps = f" *(depends on: {', '.join(task.depends_on)})*" if task.depends_on else ""
            rev_tag = f" `[v{task.introduced_in_revision}]`" if task.introduced_in_revision > 1 else ""

            if task.status == TaskStatus.SUPERSEDED:
                lines.append(f"- {icon} ~~**{task.id}: {task.title}**~~{rev_tag}")
                if task.superseded_reason:
                    lines.append(f"  - *Superseded:* {task.superseded_reason}")
            else:
                lines.append(f"- {icon} **{task.id}: {task.title}**{rev_tag}{deps}")
                lines.append(f"  - *Criteria:* {task.acceptance_criteria}")
                if task.summary:
                    lines.append(f"  - *Result:* {task.summary}")

        if plan.history:
            lines.extend(["", "## Replan History", ""])
            for diff in plan.history:
                added = ", ".join(diff.added_task_ids) or "none"
                superseded = ", ".join(diff.superseded_task_ids) or "none"
                lines.append(
                    f"- **v{diff.from_revision} -> v{diff.to_revision}** ({diff.timestamp}): {diff.reason}"
                )
                lines.append(f"  - Added: `{added}` | Superseded: `{superseded}`")

        lines.append("")
        return "\n".join(lines)
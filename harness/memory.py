from __future__ import annotations

from typing import Any

from harness.config import HarnessConfig
from harness.models import LoopPhase, Plan, Task, TaskStatus, TraceEvent, VerificationResult


class MemoryManager:
    """Управляет сжатым рабочим контекстом, RO/RW-памятью и полным audit-логом в trace.jsonl."""

    def __init__(self, config: HarnessConfig) -> None:
        self.config = config
        self.config.state_dir.mkdir(parents=True, exist_ok=True)
        self.config.memory_dir.mkdir(parents=True, exist_ok=True)
        self.events: list[TraceEvent] = []

    def read_constitution(self) -> str:
        """Read-Only инженерная конституция проекта."""
        if not self.config.constitution_path.exists():
            return ""
        return self.config.constitution_path.read_text(encoding="utf-8").strip()

    def read_lessons(self) -> str:
        """Read-Write долговременная память уроков (обновляется через Dreaming)."""
        if not self.config.lessons_path.exists():
            return ""
        return self.config.lessons_path.read_text(encoding="utf-8").strip()

    def record(
        self,
        step: int,
        phase: LoopPhase,
        message: str,
        task_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> TraceEvent:
        event = TraceEvent(
            step=step,
            phase=phase,
            task_id=task_id,
            message=message,
            payload=payload or {},
        )
        self.events.append(event)
        with self.config.trace_path.open("a", encoding="utf-8") as fh:
            fh.write(event.model_dump_json() + "\n")
        return event

    def build_working_context(
        self,
        plan: Plan,
        active_task: Task | None,
        last_verification: VerificationResult | None = None,
        workspace_files: list[str] | None = None,
        available_skills: list[str] | None = None,
        loaded_skills_content: dict[str, str] | None = None,
    ) -> str:
        """Собирает компактный контекст без раздувания окна старыми логами."""
        sections: list[str] = [
            f"GOAL: {plan.goal}",
            f"PLAN REVISION: v{plan.revision}",
        ]

        constitution = self.read_constitution()
        if constitution:
            sections.append(f"ENGINEERING CONSTITUTION (READ-ONLY, BINDING):\n{constitution}")

        lessons = self.read_lessons()
        if lessons:
            sections.append(f"MEMORY / PAST LESSONS:\n{lessons}")

        if available_skills:
            sections.append(
                "AVAILABLE SKILLS (call load_skill(name) if needed): "
                + ", ".join(available_skills)
            )

        if loaded_skills_content:
            skill_blocks = [
                f"--- SKILL: {name} ---\n{text}"
                for name, text in loaded_skills_content.items()
            ]
            sections.append("LOADED SKILLS:\n" + "\n\n".join(skill_blocks))

        if workspace_files is not None:
            files_str = ", ".join(workspace_files) if workspace_files else "(empty)"
            sections.append(f"WORKSPACE FILES: {files_str}")

        completed = [t for t in plan.tasks if t.status == TaskStatus.DONE]
        if completed:
            lines = [f"- {t.id} ({t.title}): {t.summary or 'done'}" for t in completed]
            sections.append("COMPLETED TASKS (COMPRESSED):\n" + "\n".join(lines))

        superseded = [t for t in plan.tasks if t.status == TaskStatus.SUPERSEDED]
        if superseded:
            lines = [
                f"- {t.id} ({t.title}): superseded ({t.superseded_reason or 'replanned'})"
                for t in superseded
            ]
            sections.append("SUPERSEDED TASKS:\n" + "\n".join(lines))

        pending = [t for t in plan.tasks if t.status == TaskStatus.PENDING]
        if pending:
            lines = [f"- {t.id}: {t.title} (depends_on={t.depends_on})" for t in pending]
            sections.append("UPCOMING TASKS:\n" + "\n".join(lines))

        if active_task is not None:
            sections.append(
                "ACTIVE TASK:\n"
                f"  id: {active_task.id}\n"
                f"  title: {active_task.title}\n"
                f"  description: {active_task.description}\n"
                f"  acceptance_criteria: {active_task.acceptance_criteria}\n"
                f"  attempts: {active_task.attempts}"
            )

        if last_verification is not None:
            status = "PASSED" if last_verification.passed else "FAILED"
            trimmed_output = last_verification.raw_output[-1500:]
            sections.append(
                f"LAST VERIFICATION ({status}): {last_verification.summary}\n"
                f"OUTPUT (tail):\n{trimmed_output}"
            )

        return "\n\n".join(sections)

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class TaskStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    FAILED = "failed"
    SUPERSEDED = "superseded"  # Отменена/заменена при динамическом replan


class LoopPhase(str, Enum):
    INIT = "INIT"
    PLAN = "PLAN"
    ACT = "ACT"
    VERIFY = "VERIFY"
    REPLAN = "REPLAN"
    DONE = "DONE"
    ESCALATED = "ESCALATED"
    REVIEW = "REVIEW"
    DREAM = "DREAM"


class Task(BaseModel):
    id: str = Field(..., description="Уникальный ID задачи, например T1, T2")
    title: str = Field(..., description="Короткое название шага")
    description: str = Field(..., description="Что именно нужно сделать")
    acceptance_criteria: str = Field(..., description="Как понять, что шаг выполнен")
    depends_on: list[str] = Field(default_factory=list)
    status: TaskStatus = TaskStatus.PENDING
    attempts: int = 0
    summary: str | None = Field(
        default=None,
        description="Сжатый итог шага (используется для context compression)",
    )
    introduced_in_revision: int = 1
    superseded_reason: str | None = None


class PlanDiff(BaseModel):
    """Фиксация динамической перестройки плана: что и почему поменялось."""

    from_revision: int
    to_revision: int
    reason: str
    added_task_ids: list[str] = Field(default_factory=list)
    superseded_task_ids: list[str] = Field(default_factory=list)
    timestamp: str = Field(default_factory=utc_now_iso)


class Plan(BaseModel):
    """Живой план как состояние (Single Source of Truth)."""

    goal: str
    revision: int = 1
    tasks: list[Task] = Field(default_factory=list)
    history: list[PlanDiff] = Field(default_factory=list)
    updated_at: str = Field(default_factory=utc_now_iso)

    def get_task(self, task_id: str) -> Task | None:
        for task in self.tasks:
            if task.id == task_id:
                return task
        return None

    def get_next_task(self) -> Task | None:
        """Возвращает первую pending-задачу, у которой закрыты все зависимости."""
        done_ids = {t.id for t in self.tasks if t.status == TaskStatus.DONE}
        for task in self.tasks:
            if task.status != TaskStatus.PENDING:
                continue
            if all(dep in done_ids for dep in task.depends_on):
                return task
        return None

    def is_complete(self) -> bool:
        active = [t for t in self.tasks if t.status != TaskStatus.SUPERSEDED]
        return bool(active) and all(t.status == TaskStatus.DONE for t in active)

    def touch(self) -> None:
        self.updated_at = utc_now_iso()


# --- Контракты для ответов LLM ---


class PlannedTaskDraft(BaseModel):
    id: str
    title: str
    description: str
    acceptance_criteria: str
    depends_on: list[str] = Field(default_factory=list)


class InitialPlanResponse(BaseModel):
    rationale: str
    tasks: list[PlannedTaskDraft]


class ReplanResponse(BaseModel):
    reason: str
    superseded_task_ids: list[str] = Field(default_factory=list)
    new_tasks: list[PlannedTaskDraft] = Field(default_factory=list)


class ToolCallSpec(BaseModel):
    tool: str = Field(..., description="Имя инструмента: read_file, write_file, list_dir, run_pytest")
    args: dict[str, Any] = Field(default_factory=dict)


class ActResponse(BaseModel):
    thought: str = Field(..., description="Краткое рассуждение перед действием")
    tool_calls: list[ToolCallSpec] = Field(default_factory=list)
    task_summary: str = Field(..., description="1-строчный итог изменений для сжатой памяти")
    run_verification: bool = Field(
        default=True,
        description="Нужно ли запускать детерминированную проверку (pytest) после шага",
    )


# --- Контракты для исполнения, верификации и наблюдаемости ---


class ToolResult(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    ok: bool
    output: str


class VerificationResult(BaseModel):
    passed: bool
    command: str
    exit_code: int
    summary: str
    raw_output: str


class TraceEvent(BaseModel):
    timestamp: str = Field(default_factory=utc_now_iso)
    step: int
    phase: LoopPhase
    task_id: str | None = None
    message: str
    payload: dict[str, Any] = Field(default_factory=dict)
    schema_version: str = "1.0"

class ReviewVerdict(BaseModel):
    """Вердикт независимого adversarial-ревьюера со свежим контекстом."""

    approved: bool
    summary: str
    issues: list[str] = Field(default_factory=list)

class DreamReport(BaseModel):
    """Результат out-of-band консолидации памяти (Dreaming) после прогона."""

    lessons: list[str] = Field(default_factory=list)
    recurring_mistakes: list[str] = Field(default_factory=list)
    summary: str = ""

class LoopState(BaseModel):
    goal: str
    phase: LoopPhase = LoopPhase.INIT
    step: int = 0
    replans_used: int = 0
    tokens_used: int = 0
    active_task_id: str | None = None
    plan: Plan | None = None
    last_verification: VerificationResult | None = None
    last_error: str | None = None
    loaded_skills: list[str] = Field(default_factory=list)
    last_review: ReviewVerdict | None = None

from __future__ import annotations

from harness.llm import LLMClient
from harness.models import (
    InitialPlanResponse,
    Plan,
    PlanDiff,
    ReplanResponse,
    Task,
    TaskStatus,
    VerificationResult,
)


class Planner:
    """Генерирует структурированный план и динамически перестраивает его при сбоях."""

    def __init__(self, llm: LLMClient) -> None:
        self.llm = llm

    def create_plan(self, goal: str, workspace_files: list[str]) -> Plan:
        system_prompt = (
            "You are a senior software architect acting as the Planner in an agentic harness.\n"
            "Break the user's goal into 3-5 small, verifiable engineering tasks.\n"
            "Rules:\n"
            "- Task IDs must be T1, T2, T3...\n"
            "- First task should inspect existing files.\n"
            "- Every task must have concrete acceptance_criteria.\n"
            "- Keep dependencies minimal and acyclic."
        )
        user_prompt = (
            f"GOAL:\n{goal}\n\n"
            f"WORKSPACE FILES:\n{', '.join(workspace_files) if workspace_files else '(empty)'}"
        )

        resp = self.llm.complete_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=InitialPlanResponse,
        )

        tasks = [
            Task(
                id=draft.id,
                title=draft.title,
                description=draft.description,
                acceptance_criteria=draft.acceptance_criteria,
                depends_on=draft.depends_on,
                introduced_in_revision=1,
            )
            for draft in resp.tasks
        ]
        return Plan(goal=goal, revision=1, tasks=tasks)

    def replan(
        self,
        plan: Plan,
        failed_task: Task,
        verification: VerificationResult,
        working_context: str,
    ) -> PlanDiff:
        system_prompt = (
            "You are the Replanner in an agentic harness.\n"
            "A task failed verification. Update the plan dynamically:\n"
            "- Mark obsolete pending tasks as superseded_task_ids (do NOT supersede DONE tasks).\n"
            "- Add 1-3 new focused tasks with unique IDs (e.g., T4, T5) to fix the root cause.\n"
            "- Ensure depends_on only references DONE tasks or newly added tasks."
        )
        user_prompt = (
            f"{working_context}\n\n"
            f"FAILED TASK: {failed_task.id} ({failed_task.title})\n"
            f"VERIFICATION SUMMARY: {verification.summary}\n"
            f"VERIFICATION OUTPUT:\n{verification.raw_output[-1500:]}"
        )

        resp = self.llm.complete_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=ReplanResponse,
        )

        old_rev = plan.revision
        new_rev = old_rev + 1
        plan.revision = new_rev

        superseded_ids: list[str] = []
        target_superseded = set(resp.superseded_task_ids) | {failed_task.id}
        for task in plan.tasks:
            if task.id in target_superseded and task.status in (
                TaskStatus.PENDING,
                TaskStatus.FAILED,
            ):
                task.status = TaskStatus.SUPERSEDED
                task.superseded_reason = resp.reason
                superseded_ids.append(task.id)

        existing_ids = {t.id for t in plan.tasks}
        done_ids = {t.id for t in plan.tasks if t.status == TaskStatus.DONE}
        added_ids: list[str] = []

        for draft in resp.new_tasks:
            new_id = draft.id
            if new_id in existing_ids:
                new_id = f"T{len(existing_ids) + 1}"
            existing_ids.add(new_id)

            # Санитайзер графа: оставляем только DONE-задачи и уже добавленные в этом реплане
            valid_deps = [d for d in draft.depends_on if d in done_ids or d in added_ids]

            plan.tasks.append(
                Task(
                    id=new_id,
                    title=draft.title,
                    description=draft.description,
                    acceptance_criteria=draft.acceptance_criteria,
                    depends_on=valid_deps,
                    introduced_in_revision=new_rev,
                )
            )
            added_ids.append(new_id)

        diff = PlanDiff(
            from_revision=old_rev,
            to_revision=new_rev,
            reason=resp.reason,
            added_task_ids=added_ids,
            superseded_task_ids=superseded_ids,
        )
        plan.history.append(diff)
        plan.touch()
        return diff

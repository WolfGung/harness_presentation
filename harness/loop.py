from __future__ import annotations

from collections.abc import Callable

from harness.config import HarnessConfig
from harness.llm import LLMClient
from harness.memory import MemoryManager
from harness.models import (
    ActResponse,
    LoopPhase,
    LoopState,
    Task,
    TaskStatus,
)
from harness.planner import Planner
from harness.tools import SandboxTools
from harness.workspace import WorkspaceStore

UpdateCallback = Callable[[LoopState, str], None]


class AgentLoop:
    """Конечный автомат агентского harness: Goal -> Plan -> Act -> Verify -> Replan."""

    def __init__(
        self,
        config: HarnessConfig,
        on_update: UpdateCallback | None = None,
    ) -> None:
        self.config = config
        self.on_update = on_update

        self.store = WorkspaceStore(config)
        self.memory = MemoryManager(config)
        self.tools = SandboxTools(config)
        self.llm = LLMClient(config)
        self.planner = Planner(self.llm)

    def _emit(self, state: LoopState, message: str, payload: dict | None = None) -> None:
        state.tokens_used = self.llm.tokens_used
        self.memory.record(
            step=state.step,
            phase=state.phase,
            task_id=state.active_task_id,
            message=message,
            payload=payload,
        )
        if self.on_update:
            self.on_update(state, message)

    def run(self, goal: str) -> LoopState:
        self.store.reset_state()
        state = LoopState(goal=goal, phase=LoopPhase.INIT)
        self._emit(state, f"Initialized harness (model={self.config.model}, demo={self.config.demo_mode})")

        # 1. PLAN
        state.phase = LoopPhase.PLAN
        files = self.tools.list_files()
        self._emit(state, f"Building initial plan for {len(files)} sandbox files...")

        plan = self.planner.create_plan(goal=goal, workspace_files=files)
        state.plan = plan
        self.store.save_plan(plan)
        self._emit(state, f"Plan v{plan.revision} created with {len(plan.tasks)} tasks")

        # 2. MAIN LOOP
        while state.step < self.config.max_steps:
            if self.llm.tokens_used >= self.config.max_tokens_budget:
                state.phase = LoopPhase.ESCALATED
                state.last_error = "Token budget exceeded"
                self._emit(state, "ESCALATED: token budget exceeded")
                return state

            if plan.is_complete():
                state.phase = LoopPhase.DONE
                state.active_task_id = None
                self.store.save_plan(plan)
                self._emit(state, "All active tasks completed and verified.")
                return state

            task = plan.get_next_task()
            if task is None:
                state.phase = LoopPhase.ESCALATED
                state.last_error = "No runnable tasks left (dependency deadlock or unresolved failure)"
                self._emit(state, f"ESCALATED: {state.last_error}")
                return state

            state.step += 1
            state.active_task_id = task.id
            task.status = TaskStatus.IN_PROGRESS
            task.attempts += 1
            self.store.save_plan(plan)

            # 3. ACT
            state.phase = LoopPhase.ACT
            self._emit(state, f"Executing {task.id}: {task.title} (attempt {task.attempts})")

            act_resp = self._act_on_task(state, task)
            self._emit(state, f"Thought: {act_resp.thought}")

            for call in act_resp.tool_calls:
                res = self.tools.execute(call.tool, call.args)
                status_tag = "OK" if res.ok else "ERR"
                short_args = ", ".join(
                    f"{k}={repr(v)[:40]}" for k, v in call.args.items() if k != "content"
                )
                self._emit(
                    state,
                    f"Tool {call.tool}({short_args}) -> [{status_tag}]",
                    payload={"tool": call.tool, "ok": res.ok},
                )

            # 4. VERIFY
            if not act_resp.run_verification:
                task.status = TaskStatus.DONE
                task.summary = act_resp.task_summary
                self.store.save_plan(plan)
                self._emit(state, f"{task.id} completed (no verification required).")
                continue

            state.phase = LoopPhase.VERIFY
            self._emit(state, f"Running deterministic verification: {self.config.verify_command}")
            verification = self.tools.run_pytest()
            state.last_verification = verification

            if verification.passed:
                task.status = TaskStatus.DONE
                task.summary = f"{act_resp.task_summary} | Verify: {verification.summary}"
                self.store.save_plan(plan)
                self._emit(state, f"VERIFY PASSED: {verification.summary}")
                continue

            # Verification failed -> динамический REPLAN
            task.status = TaskStatus.FAILED
            task.summary = f"Failed verification: {verification.summary}"
            self.store.save_plan(plan)
            self._emit(state, f"VERIFY FAILED: {verification.summary}")

            if state.replans_used >= self.config.max_replans:
                state.phase = LoopPhase.ESCALATED
                state.last_error = f"Max replans ({self.config.max_replans}) reached"
                self._emit(state, f"ESCALATED: {state.last_error}")
                return state

            state.phase = LoopPhase.REPLAN
            state.replans_used += 1
            self._emit(state, f"Triggering dynamic replan (#{state.replans_used})...")

            ctx = self.memory.build_working_context(
                plan=plan,
                active_task=task,
                last_verification=verification,
                workspace_files=self.tools.list_files(),
            )
            diff = self.planner.replan(
                plan=plan,
                failed_task=task,
                verification=verification,
                working_context=ctx,
            )
            self.store.save_plan(plan)
            self._emit(
                state,
                f"Plan updated v{diff.from_revision} -> v{diff.to_revision}: {diff.reason}",
                payload=diff.model_dump(),
            )

        state.phase = LoopPhase.ESCALATED
        state.last_error = f"Max steps ({self.config.max_steps}) reached"
        self._emit(state, f"ESCALATED: {state.last_error}")
        return state

    def _act_on_task(self, state: LoopState, task: Task) -> ActResponse:
        assert state.plan is not None
        system_prompt = (
            "You are the Executor in an agentic coding harness.\n"
            "Complete ONLY the ACTIVE TASK using available tools:\n"
            "- list_dir()\n"
            "- read_file(path: str)\n"
            "- write_file(path: str, content: str)\n"
            "- run_pytest()\n"
            "Current file contents are already provided below. Do NOT just re-read files — "
            "if code changes are needed, call write_file with the complete updated file content.\n"
            "Set run_verification=true whenever you modify code or want pytest to validate the task."
        )
        files = self.tools.list_files()
        ctx = self.memory.build_working_context(
            plan=state.plan,
            active_task=task,
            last_verification=state.last_verification,
            workspace_files=files,
        )

        # Подкладываем актуальный код песочницы, чтобы модель не была «слепой»
        snapshots: list[str] = []
        for rel_path in files:
            res = self.tools.read_file(rel_path)
            if res.ok:
                snapshots.append(f"--- FILE: {rel_path} ---\n{res.output}")
        if snapshots:
            ctx += "\n\nCURRENT FILE CONTENTS:\n" + "\n\n".join(snapshots)

        return self.llm.complete_structured(
            system_prompt=system_prompt,
            user_prompt=ctx,
            response_model=ActResponse,
        )

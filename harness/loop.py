from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from harness.config import HarnessConfig
from harness.dreamer import Dreamer
from harness.linter import StructuralLinter
from harness.llm import LLMClient
from harness.memory import MemoryManager
from harness.models import (
    ActResponse,
    LoopPhase,
    LoopState,
    Task,
    TaskStatus,
    VerificationResult,
)
from harness.planner import Planner
from harness.reviewer import AdversarialReviewer
from harness.tools import SandboxTools
from harness.workspace import WorkspaceStore

UpdateCallback = Callable[[LoopState, str], None]


class AgentLoop:
    """Конечный автомат: Goal/Ticket -> Plan -> Act -> Verify (pytest+lint) -> Review -> Replan -> Done -> Dream."""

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
        self.linter = StructuralLinter(config)
        self.llm = LLMClient(config)
        self.planner = Planner(self.llm)
        self.reviewer = AdversarialReviewer(self.llm)
        self.dreamer = Dreamer(config, self.llm)
        self._loaded_skills_content: dict[str, str] = {}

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

    def _collect_snapshots(self) -> dict[str, str]:
        snapshots: dict[str, str] = {}
        for rel_path in self.tools.list_files():
            res = self.tools.read_file(rel_path)
            if res.ok:
                snapshots[rel_path] = res.output
        return snapshots

    def run(self, goal: str, enable_dream: bool = False) -> LoopState:
        self.store.reset_state()
        self._loaded_skills_content.clear()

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

        # 2. MAIN INNER LOOP
        while state.step < self.config.max_steps:
            if self.llm.tokens_used >= self.config.max_tokens_budget:
                state.phase = LoopPhase.ESCALATED
                state.last_error = "Token budget exceeded"
                self._emit(state, "ESCALATED: token budget exceeded")
                break

            if plan.is_complete():
                # 5. ADVERSARIAL REVIEW (свежий контекст перед DONE)
                state.phase = LoopPhase.REVIEW
                state.active_task_id = None
                self._emit(state, "Spawning Adversarial Reviewer subagent (fresh context)...")

                verdict = self.reviewer.review(
                    goal=goal,
                    constitution=self.memory.read_constitution(),
                    file_snapshots=self._collect_snapshots(),
                )
                state.last_review = verdict

                if verdict.approved:
                    state.phase = LoopPhase.DONE
                    self.store.save_plan(plan)
                    self._emit(state, f"REVIEW APPROVED: {verdict.summary}")
                    break

                # Ревьюер завернул решение -> динамический REPLAN
                self._emit(state, f"REVIEW REJECTED: {verdict.summary}")
                if state.replans_used >= self.config.max_replans:
                    state.phase = LoopPhase.ESCALATED
                    state.last_error = "Review rejected and max replans reached"
                    self._emit(state, f"ESCALATED: {state.last_error}")
                    break

                review_fail = VerificationResult(
                    passed=False,
                    command="adversarial_reviewer",
                    exit_code=1,
                    summary=verdict.summary,
                    raw_output="\n".join(verdict.issues) or verdict.summary,
                )
                last_task = plan.tasks[-1]
                self._trigger_replan(state, last_task, review_fail)
                continue

            task = plan.get_next_task()
            if task is None:
                state.phase = LoopPhase.ESCALATED
                state.last_error = "No runnable tasks left (dependency deadlock or unresolved failure)"
                self._emit(state, f"ESCALATED: {state.last_error}")
                break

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
                if call.tool == "load_skill" and res.ok:
                    skill_name = str(res.args.get("name", ""))
                    if skill_name and skill_name not in self._loaded_skills_content:
                        self._loaded_skills_content[skill_name] = res.output
                        state.loaded_skills.append(skill_name)

                status_tag = "OK" if res.ok else "ERR"
                short_args = ", ".join(
                    f"{k}={repr(v)[:40]}" for k, v in call.args.items() if k != "content"
                )
                self._emit(
                    state,
                    f"Tool {call.tool}({short_args}) -> [{status_tag}]",
                    payload={"tool": call.tool, "ok": res.ok},
                )

            # 4. VERIFY (pytest + StructuralLinter)
            if not act_resp.run_verification:
                task.status = TaskStatus.DONE
                task.summary = act_resp.task_summary
                self.store.save_plan(plan)
                self._emit(state, f"{task.id} completed (no verification required).")
                continue

            state.phase = LoopPhase.VERIFY
            self._emit(state, f"Running deterministic verification: {self.config.verify_command} + linter")

            verification = self.tools.run_pytest()
            if verification.passed:
                lint_res = self.linter.run()
                if not lint_res.passed:
                    verification = lint_res

            state.last_verification = verification

            if verification.passed:
                task.status = TaskStatus.DONE
                task.summary = f"{act_resp.task_summary} | Verify: {verification.summary}"
                self.store.save_plan(plan)
                self._emit(state, f"VERIFY PASSED: {verification.summary}")
                continue

            task.status = TaskStatus.FAILED
            task.summary = f"Failed verification: {verification.summary}"
            self.store.save_plan(plan)
            self._emit(state, f"VERIFY FAILED: {verification.summary}")

            if state.replans_used >= self.config.max_replans:
                state.phase = LoopPhase.ESCALATED
                state.last_error = f"Max replans ({self.config.max_replans}) reached"
                self._emit(state, f"ESCALATED: {state.last_error}")
                break

            self._trigger_replan(state, task, verification)

        else:
            state.phase = LoopPhase.ESCALATED
            state.last_error = f"Max steps ({self.config.max_steps}) reached"
            self._emit(state, f"ESCALATED: {state.last_error}")

        # 6. OUT-OF-BAND DREAMING (Memory Consolidation)
        if enable_dream:
            final_phase = state.phase
            state.phase = LoopPhase.DREAM
            self._emit(state, "Running out-of-band Dreaming (trace.jsonl -> memory/LESSONS.md)...")
            report = self.dreamer.run()
            self._emit(state, f"DREAM COMPLETE: {len(report.lessons)} lesson(s) consolidated.")
            state.phase = final_phase
            if self.on_update:
                self.on_update(state, f"Pipeline finished with status: {state.phase.value}")

        return state

    def run_factory(self, enable_dream: bool = True) -> list[tuple[str, LoopState]]:
        """Outer Loop: обрабатывает все тикеты-спеки из tickets/*.md."""
        results: list[tuple[str, LoopState]] = []
        if not self.config.tickets_dir.exists():
            return results

        for ticket_path in sorted(self.config.tickets_dir.glob("*.md")):
            goal_text = ticket_path.read_text(encoding="utf-8").strip()
            final_state = self.run(goal=goal_text, enable_dream=enable_dream)
            results.append((ticket_path.name, final_state))
        return results

    def _trigger_replan(
        self,
        state: LoopState,
        failed_task: Task,
        verification: VerificationResult,
    ) -> None:
        assert state.plan is not None
        state.phase = LoopPhase.REPLAN
        state.replans_used += 1
        self._emit(state, f"Triggering dynamic replan (#{state.replans_used})...")

        ctx = self.memory.build_working_context(
            plan=state.plan,
            active_task=failed_task,
            last_verification=verification,
            workspace_files=self.tools.list_files(),
            available_skills=self.tools.list_skills(),
            loaded_skills_content=self._loaded_skills_content,
        )
        diff = self.planner.replan(
            plan=state.plan,
            failed_task=failed_task,
            verification=verification,
            working_context=ctx,
        )
        self.store.save_plan(state.plan)
        self._emit(
            state,
            f"Plan updated v{diff.from_revision} -> v{diff.to_revision}: {diff.reason}",
            payload=diff.model_dump(),
        )

    def _act_on_task(self, state: LoopState, task: Task) -> ActResponse:
        assert state.plan is not None
        system_prompt = (
            "You are the Executor in an agentic coding harness.\n"
            "Complete ONLY the ACTIVE TASK using minimal primitives:\n"
            "- list_dir()\n"
            "- read_file(path: str)\n"
            "- write_file(path: str, content: str)\n"
            "- load_skill(name: str)  # Progressive disclosure of domain rules\n"
            "- run_pytest()\n"
            "Current file contents are already provided below. Do NOT just re-read files — "
            "if code changes are needed, call write_file with the complete updated file content.\n"
            "Strictly follow ENGINEERING CONSTITUTION rules. "
            "Set run_verification=true whenever you modify code."
        )
        files = self.tools.list_files()
        ctx = self.memory.build_working_context(
            plan=state.plan,
            active_task=task,
            last_verification=state.last_verification,
            workspace_files=files,
            available_skills=self.tools.list_skills(),
            loaded_skills_content=self._loaded_skills_content,
        )

        snapshots = self._collect_snapshots()
        if snapshots:
            ctx += "\n\nCURRENT FILE CONTENTS:\n" + "\n\n".join(
                f"--- FILE: {p} ---\n{c}" for p, c in snapshots.items()
            )

        return self.llm.complete_structured(
            system_prompt=system_prompt,
            user_prompt=ctx,
            response_model=ActResponse,
        )

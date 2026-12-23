from __future__ import annotations

from collections import deque

from rich.console import Console, Group
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from harness.config import HarnessConfig
from harness.models import LoopPhase, LoopState, TaskStatus

PHASE_STYLES = {
    LoopPhase.INIT: "bold cyan",
    LoopPhase.PLAN: "bold blue",
    LoopPhase.ACT: "bold yellow",
    LoopPhase.VERIFY: "bold magenta",
    LoopPhase.REPLAN: "bold red",
    LoopPhase.DONE: "bold green",
    LoopPhase.ESCALATED: "bold white on red",
    LoopPhase.REVIEW: "bold bright_cyan",
    LoopPhase.DREAM: "bold bright_magenta",
}

TASK_STATUS_RENDER = {
    TaskStatus.PENDING: ("[ ]", "dim"),
    TaskStatus.IN_PROGRESS: ("[>]", "bold yellow"),
    TaskStatus.DONE: ("[x]", "bold green"),
    TaskStatus.FAILED: ("[!]", "bold red"),
    TaskStatus.SUPERSEDED: ("[-]", "strike dim"),
}


class HarnessDashboard:
    """Полноэкранный Rich Live-дашборд для демонстрации агентского контура."""

    def __init__(self, config: HarnessConfig, max_log_lines: int = 26) -> None:
        self.config = config
        self.console = Console()
        self.logs: deque[tuple[str, str]] = deque(maxlen=max_log_lines)
        self.layout = self._build_layout()
        self._live: Live | None = None

    def _build_layout(self) -> Layout:
        layout = Layout(name="root")
        layout.split_column(
            Layout(name="header", size=5),
            Layout(name="body", ratio=1),
            Layout(name="footer", size=3),
        )
        layout["body"].split_row(
            Layout(name="plan", ratio=5),
            Layout(name="stream", ratio=6),
        )
        return layout

    def start(self, initial_state: LoopState) -> None:
        self._render(initial_state)
        self._live = Live(
            self.layout,
            console=self.console,
            screen=True,
            refresh_per_second=8,
        )
        self._live.start()

    def stop(self) -> None:
        if self._live is not None:
            self._live.stop()
            self._live = None

    def on_update(self, state: LoopState, message: str) -> None:
        phase_tag = state.phase.value
        self.logs.append((phase_tag, message))
        self._render(state)
        if self._live is not None:
            self._live.refresh()

    def _render(self, state: LoopState) -> None:
        self.layout["header"].update(self._render_header(state))
        self.layout["plan"].update(self._render_plan(state))
        self.layout["stream"].update(self._render_stream(state))
        self.layout["footer"].update(self._render_footer(state))

    def _render_header(self, state: LoopState) -> Panel:
        phase_style = PHASE_STYLES.get(state.phase, "bold white")
        rev = f"v{state.plan.revision}" if state.plan else "v0"
        mode_label = "DEMO (deterministic)" if self.config.demo_mode else f"LIVE ({self.config.model})"

        title = Text()
        title.append(" AGENT HARNESS ", style="bold black on cyan")
        title.append(f"  Phase: ", style="dim")
        title.append(f" {state.phase.value} ", style=phase_style)
        title.append(
            f"  |  Step: {state.step}/{self.config.max_steps}"
            f"  |  Plan: {rev}"
            f"  |  Replans: {state.replans_used}/{self.config.max_replans}"
            f"  |  Tokens: {state.tokens_used:,}",
            style="white",
        )

        body = Text()
        short_goal = state.goal.splitlines()[0].lstrip("# ").strip()
        body.append("Goal: ", style="bold cyan")
        body.append(short_goal, style="white")
        body.append(f"\nMode: {mode_label}  |  Sandbox: {self.config.sandbox_root.name}/", style="dim")
        skills_str = ", ".join(state.loaded_skills) if state.loaded_skills else "none"
        body.append(
            f"\nMode: {mode_label}  |  Sandbox: {self.config.sandbox_root.name}/  |  Skills: {skills_str}",
            style="dim",
        )

        return Panel(body, title=title, border_style="cyan")

    def _render_plan(self, state: LoopState) -> Panel:
        if state.plan is None:
            return Panel(Text("Waiting for Planner...", style="dim"), title="Live Plan (Single Source of Truth)")

        table = Table(expand=True, box=None, pad_edge=False)
        table.add_column("St", width=4, no_wrap=True)
        table.add_column("ID", width=4, no_wrap=True)
        table.add_column("Task & Criteria", ratio=1)
        table.add_column("Rev", width=4, justify="right")

        for task in state.plan.tasks:
            icon, style = TASK_STATUS_RENDER.get(task.status, ("[ ]", "white"))
            desc_text = Text(task.title, style=style)
            if task.summary:
                desc_text.append(f"\n  -> {task.summary}", style="dim")
            elif task.status == TaskStatus.SUPERSEDED and task.superseded_reason:
                desc_text.append(f"\n  -> superseded", style="dim red")

            rev_style = "bold magenta" if task.introduced_in_revision > 1 else "dim"
            table.add_row(
                Text(icon, style=style),
                Text(task.id, style=style),
                desc_text,
                Text(f"v{task.introduced_in_revision}", style=rev_style),
            )

        elements: list = [table]

        if state.plan.history:
            diff_lines = Text("\nReplan History:\n", style="bold red")
            for diff in state.plan.history:
                diff_lines.append(
                    f"  v{diff.from_revision} -> v{diff.to_revision}: {diff.reason}\n",
                    style="yellow",
                )
            elements.append(diff_lines)

        return Panel(
            Group(*elements),
            title=f"Live Plan v{state.plan.revision} (.harness/PLAN.md)",
            border_style="blue",
        )

    def _render_stream(self, state: LoopState) -> Panel:
        text = Text()
        for phase_tag, msg in self.logs:
            style = "white"
            if phase_tag == "REPLAN":
                style = "bold red"
            elif phase_tag == "VERIFY":
                style = "magenta"
            elif phase_tag == "DONE":
                style = "bold green"
            elif phase_tag == "ACT":
                style = "yellow"
            text.append(f"[{phase_tag:<9}] ", style=style)
            text.append(f"{msg}\n", style="white")

        if state.last_verification is not None:
            v = state.last_verification
            v_style = "green" if v.passed else "red"
            text.append("\nLast Verify Output:\n", style=f"bold {v_style}")
            tail = "\n".join(v.raw_output.splitlines()[-6:])
            text.append(tail, style="dim")

        return Panel(text, title="Execution Loop (Act -> Verify -> Replan)", border_style="yellow")

    def _render_footer(self, state: LoopState) -> Panel:
        if state.phase == LoopPhase.DONE:
            msg = Text("DONE: Все задачи выполнены и верифицированы. Артефакты сохранены в .harness/", style="bold green")
        elif state.phase == LoopPhase.ESCALATED:
            msg = Text(f"ESCALATED: {state.last_error}", style="bold red")
        else:
            msg = Text("Pipeline: Goal -> Plan -> Act -> Verify -> (Replan | Next) -> Done  |  Ctrl+C to abort", style="dim")
        return Panel(msg, border_style="dim")

from __future__ import annotations

import argparse
from pathlib import Path

from rich.console import Console

from harness.config import HarnessConfig
from harness.loop import AgentLoop
from harness.models import LoopState
from harness.ui import HarnessDashboard

INITIAL_DEMO_APP = """from __future__ import annotations


class PriceCalculator:
    def __init__(self, ttl_seconds: float = 5.0) -> None:
        self.ttl_seconds = ttl_seconds
        self.compute_calls: int = 0

    def calculate_total(self, base_price: float, tax_rate: float) -> float:
        self.compute_calls += 1
        return round(base_price * (1.0 + tax_rate), 2)
"""

DEFAULT_GOAL = (
    "Add caching and input validation to PriceCalculator.calculate_total in app.py "
    "so that all tests in test_app.py pass."
)


def reset_demo_sandbox(sandbox_root: Path) -> None:
    sandbox_root.mkdir(parents=True, exist_ok=True)
    (sandbox_root / "app.py").write_text(INITIAL_DEMO_APP, encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Agentic Harness CLI")
    parser.add_argument("--goal", type=str, default=DEFAULT_GOAL, help="Цель для агента")
    parser.add_argument("--ticket", type=str, default=None, help="Путь к файлу тикета-спеки (.md)")
    parser.add_argument("--factory", action="store_true", help="Outer Loop: обработать все тикеты из tickets/")
    parser.add_argument("--dream", action="store_true", help="Запустить Dreaming (trace.jsonl -> LESSONS.md)")
    parser.add_argument("--sandbox", type=str, default="demo_sandbox", help="Путь к песочнице")
    parser.add_argument("--model", type=str, default=None, help="Переопределить модель OpenRouter")
    parser.add_argument("--demo-mode", action="store_true", help="Детерминированный режим без сети")
    parser.add_argument("--reset-demo", action="store_true", help="Сбросить demo_sandbox/app.py перед запуском")
    parser.add_argument("--no-ui", action="store_true", help="Вывод логов без полноэкранного TUI")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    config = HarnessConfig.from_env(
        sandbox_root=args.sandbox,
        demo_mode=args.demo_mode,
        model_override=args.model,
    )

    if args.reset_demo:
        reset_demo_sandbox(config.sandbox_root)

    goal = args.goal
    if args.ticket:
        goal = Path(args.ticket).read_text(encoding="utf-8").strip()

    console = Console()

    if args.no_ui:
        def simple_log(state: LoopState, msg: str) -> None:
            rev = state.plan.revision if state.plan else 0
            print(f"[step={state.step} rev=v{rev} {state.phase.value}] {msg}")

        loop = AgentLoop(config=config, on_update=simple_log)
        if args.factory:
            results = loop.run_factory(enable_dream=args.dream)
            final_state = results[-1][1] if results else LoopState(goal="No tickets found")
        else:
            final_state = loop.run(goal, enable_dream=args.dream)
    else:
        dashboard = HarnessDashboard(config=config)
        initial = LoopState(goal=goal)
        dashboard.start(initial)
        try:
            loop = AgentLoop(config=config, on_update=dashboard.on_update)
            if args.factory:
                results = loop.run_factory(enable_dream=args.dream)
                final_state = results[-1][1] if results else initial
            else:
                final_state = loop.run(goal, enable_dream=args.dream)
            input()  # Держим финальный экран до нажатия Enter
        except KeyboardInterrupt:
            final_state = initial
        finally:
            dashboard.stop()

    console.print(f"\n[bold]Final Phase:[/bold] {final_state.phase.value}")
    console.print(f"[bold]Plan artifact:[/bold] {config.plan_md_path}")
    console.print(f"[bold]Trace artifact:[/bold] {config.trace_path}")
    if args.dream:
        console.print(f"[bold]Memory artifact:[/bold] {config.lessons_path}")


if __name__ == "__main__":
    main()

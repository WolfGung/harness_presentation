from __future__ import annotations

from harness.config import HarnessConfig
from harness.llm import LLMClient
from harness.models import DreamReport, utc_now_iso


class Dreamer:
    """Out-of-band консолидация памяти: разбирает trace.jsonl и обновляет LESSONS.md."""

    def __init__(self, config: HarnessConfig, llm: LLMClient) -> None:
        self.config = config
        self.llm = llm

    def run(self) -> DreamReport:
        self.config.memory_dir.mkdir(parents=True, exist_ok=True)

        trace_text = ""
        if self.config.trace_path.exists():
            lines = self.config.trace_path.read_text(encoding="utf-8").splitlines()
            # Берём хвост трейса, чтобы не перегружать контекст
            trace_text = "\n".join(lines[-80:])

        existing_lessons = ""
        if self.config.lessons_path.exists():
            existing_lessons = self.config.lessons_path.read_text(encoding="utf-8")

        system_prompt = (
            "You are an out-of-band Memory Consolidation (Dreaming) agent.\n"
            "Analyze the execution trace from the completed agent run and existing LESSONS.md.\n"
            "Extract concise, actionable lessons and recurring mistakes to prevent future replans.\n"
            "Deduplicate overlapping points and keep each bullet under 1 sentence."
        )
        user_prompt = (
            f"EXISTING LESSONS:\n{existing_lessons or '(none)'}\n\n"
            f"RECENT TRACE (JSONL):\n{trace_text or '(empty)'}"
        )

        report = self.llm.complete_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=DreamReport,
        )

        self._write_lessons(report)
        return report

    def _write_lessons(self, report: DreamReport) -> None:
        lines: list[str] = [
            "# Agent Memory: Lessons Learned",
            "",
            f"*Last consolidated (Dreaming): {utc_now_iso()}*",
            "",
        ]
        if report.summary:
            lines.extend([f"**Summary:** {report.summary}", ""])

        lines.append("## Actionable Lessons")
        if report.lessons:
            lines.extend(f"- {item}" for item in report.lessons)
        else:
            lines.append("- (no lessons recorded yet)")

        lines.extend(["", "## Recurring Mistakes to Avoid"])
        if report.recurring_mistakes:
            lines.extend(f"- {item}" for item in report.recurring_mistakes)
        else:
            lines.append("- (none)")

        lines.append("")
        self.config.lessons_path.write_text("\n".join(lines), encoding="utf-8")

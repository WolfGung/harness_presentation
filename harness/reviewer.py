from __future__ import annotations

from harness.llm import LLMClient
from harness.models import ReviewVerdict


class AdversarialReviewer:
    """Субагент-ревьюер со свежим контекстом для борьбы с self-preference bias."""

    def __init__(self, llm: LLMClient) -> None:
        self.llm = llm

    def review(
        self,
        goal: str,
        constitution: str,
        file_snapshots: dict[str, str],
    ) -> ReviewVerdict:
        system_prompt = (
            "You are an independent Adversarial Code Reviewer subagent.\n"
            "You have NO prior history from the coding agent — judge ONLY the actual code.\n"
            "Check the implementation strictly against the GOAL and ENGINEERING CONSTITUTION.\n"
            "Approve (approved=true) ONLY if all requirements, edge cases, and constitution rules are met.\n"
            "If anything is missing or violates a rule, set approved=false and list concrete issues."
        )

        files_block = "\n\n".join(
            f"--- FILE: {path} ---\n{content}" for path, content in file_snapshots.items()
        )
        user_prompt = (
            f"GOAL:\n{goal}\n\n"
            f"ENGINEERING CONSTITUTION:\n{constitution or '(none)'}\n\n"
            f"CURRENT CODEBASE:\n{files_block}"
        )

        return self.llm.complete_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=ReviewVerdict,
        )
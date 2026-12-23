from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


@dataclass
class HarnessConfig:
    """Конфигурация и защитные лимиты агентского контура."""

    # Пути
    project_root: Path = field(default_factory=lambda: Path.cwd().resolve())
    sandbox_root: Path = field(default_factory=lambda: Path("demo_sandbox").resolve())
    state_dir_name: str = ".harness"

    # Настройки OpenRouter
    api_key: str = ""
    base_url: str = "https://openrouter.ai/api/v1"
    model: str = "openrouter/free"
    site_url: str = "http://localhost"
    app_name: str = "agent-harness-demo"
    temperature: float = 0.1

    # Режим работы
    demo_mode: bool = False

    # Guardrails
    max_steps: int = 20
    max_replans: int = 4
    max_attempts_per_task: int = 2
    max_tokens_budget: int = 120_000
    command_timeout_sec: int = 20
    max_stdout_bytes: int = 64_000

    # Команда верификации по умолчанию
    verify_command: str = "pytest -q"

    @property
    def state_dir(self) -> Path:
        return self.sandbox_root / self.state_dir_name

    @property
    def plan_json_path(self) -> Path:
        return self.state_dir / "plan.json"

    @property
    def plan_md_path(self) -> Path:
        return self.state_dir / "PLAN.md"

    @property
    def trace_path(self) -> Path:
        return self.state_dir / "trace.jsonl"

    @property
    def memory_dir(self) -> Path:
        return self.state_dir / "memory"

    @property
    def lessons_path(self) -> Path:
        return self.memory_dir / "LESSONS.md"

    @property
    def constitution_path(self) -> Path:
        return self.project_root / "specs" / "CONSTITUTION.md"

    @property
    def skills_dir(self) -> Path:
        return self.project_root / "skills"

    @property
    def tickets_dir(self) -> Path:
        return self.project_root / "tickets"

    @classmethod
    def from_env(
        cls,
        sandbox_root: str | Path = "demo_sandbox",
        demo_mode: bool = False,
        model_override: str | None = None,
    ) -> HarnessConfig:
        load_dotenv()

        api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
        base_url = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").strip()
        model = (model_override or os.getenv("OPENROUTER_MODEL", "openrouter/free")).strip()
        site_url = os.getenv("OPENROUTER_SITE_URL", "http://localhost").strip()
        app_name = os.getenv("OPENROUTER_APP_NAME", "agent-harness-demo").strip()

        return cls(
            project_root=Path.cwd().resolve(),
            sandbox_root=Path(sandbox_root).resolve(),
            api_key=api_key,
            base_url=base_url,
            model=model,
            site_url=site_url,
            app_name=app_name,
            demo_mode=demo_mode,
        )

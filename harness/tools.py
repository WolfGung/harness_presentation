from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from harness.config import HarnessConfig
from harness.models import ToolResult, VerificationResult


class SandboxTools:
    """Изолированные инструменты агента с защитой от выхода за пределы sandbox_root."""

    def __init__(self, config: HarnessConfig) -> None:
        self.config = config
        self.root = config.sandbox_root.resolve()

    def _resolve_safe_path(self, rel_path: str) -> Path:
        candidate = (self.root / rel_path).resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError as exc:
            raise PermissionError(f"Path escapes sandbox: {rel_path}") from exc
        if self.config.state_dir_name in candidate.parts:
            raise PermissionError(f"Direct access to {self.config.state_dir_name} is restricted")
        return candidate

    def list_files(self) -> list[str]:
        files: list[str] = []
        for path in sorted(self.root.rglob("*")):
            if path.is_dir():
                continue
            rel = path.relative_to(self.root)
            if any(
                part.startswith(".") or part == "__pycache__" or part == ".pytest_cache"
                for part in rel.parts
            ):
                continue
            files.append(rel.as_posix())
        return files

    def read_file(self, path: str) -> ToolResult:
        try:
            target = self._resolve_safe_path(path)
            if not target.exists():
                return ToolResult(tool="read_file", args={"path": path}, ok=False, output=f"File not found: {path}")
            content = target.read_text(encoding="utf-8")
            return ToolResult(tool="read_file", args={"path": path}, ok=True, output=content)
        except Exception as exc:
            return ToolResult(tool="read_file", args={"path": path}, ok=False, output=str(exc))

    def write_file(self, path: str, content: str) -> ToolResult:
        try:
            target = self._resolve_safe_path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            return ToolResult(
                tool="write_file",
                args={"path": path},
                ok=True,
                output=f"Wrote {len(content)} chars to {path}",
            )
        except Exception as exc:
            return ToolResult(tool="write_file", args={"path": path}, ok=False, output=str(exc))

    def list_skills(self) -> list[str]:
        if not self.config.skills_dir.exists():
            return []
        return sorted(p.stem for p in self.config.skills_dir.glob("*.md"))

    def load_skill(self, name: str) -> ToolResult:
        safe_name = Path(name).stem
        skill_path = self.config.skills_dir / f"{safe_name}.md"
        if not skill_path.exists():
            return ToolResult(
                tool="load_skill",
                args={"name": name},
                ok=False,
                output=f"Skill not found: {name}. Available: {', '.join(self.list_skills())}",
            )
        return ToolResult(
            tool="load_skill",
            args={"name": safe_name},
            ok=True,
            output=skill_path.read_text(encoding="utf-8"),
        )

    def _scrubbed_env(self) -> dict[str, str]:
        """Убираем секреты (API-ключи и токены) из окружения перед запуском кода песочницы."""
        blocked = ("KEY", "TOKEN", "SECRET", "PASSWORD")
        return {
            k: v
            for k, v in os.environ.items()
            if not any(word in k.upper() for word in blocked)
        }

    def run_pytest(self, extra_args: list[str] | None = None) -> VerificationResult:
        cmd = [sys.executable, "-m", "pytest", "-q", "--tb=short"]
        if extra_args:
            cmd.extend(extra_args)

        try:
            proc = subprocess.run(
                cmd,
                cwd=self.root,
                env=self._scrubbed_env(),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.config.command_timeout_sec,
            )
            raw = (proc.stdout + "\n" + proc.stderr).strip()
            if len(raw) > self.config.max_stdout_bytes:
                raw = raw[-self.config.max_stdout_bytes :] + "\n...[truncated]"
            lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
            summary = lines[-1] if lines else f"exit_code={proc.returncode}"
            return VerificationResult(
                passed=(proc.returncode == 0),
                command=" ".join(cmd),
                exit_code=proc.returncode,
                summary=summary,
                raw_output=raw,
            )
        except subprocess.TimeoutExpired:
            return VerificationResult(
                passed=False,
                command=" ".join(cmd),
                exit_code=124,
                summary=f"Verification timed out after {self.config.command_timeout_sec}s",
                raw_output="TimeoutExpired",
            )

    def execute(self, tool_name: str, args: dict[str, Any]) -> ToolResult:
        if tool_name == "list_dir":
            files = self.list_files()
            return ToolResult(tool="list_dir", args=args, ok=True, output="\n".join(files) or "(empty)")

        if tool_name == "read_file":
            return self.read_file(str(args.get("path", "")))

        if tool_name == "write_file":
            return self.write_file(str(args.get("path", "")), str(args.get("content", "")))

        if tool_name == "load_skill":
            return self.load_skill(str(args.get("name", "")))

        if tool_name == "run_pytest":
            result = self.run_pytest()
            return ToolResult(tool="run_pytest", args=args, ok=result.passed, output=result.raw_output)

        return ToolResult(tool=tool_name, args=args, ok=False, output=f"Unknown tool: {tool_name}")

from __future__ import annotations

import ast
from pathlib import Path

from harness.config import HarnessConfig
from harness.models import VerificationResult


class StructuralLinter:
    """Детерминированный линтер архитектуры с remediation-подсказками для агента."""

    def __init__(self, config: HarnessConfig, max_lines: int = 150) -> None:
        self.config = config
        self.max_lines = max_lines

    def run(self) -> VerificationResult:
        violations: list[str] = []
        py_files = sorted(
            p
            for p in self.config.sandbox_root.rglob("*.py")
            if not any(part.startswith(".") or part == "__pycache__" for part in p.parts)
            and not p.name.startswith("test_")
        )

        for path in py_files:
            rel = path.relative_to(self.config.sandbox_root).as_posix()
            violations.extend(self._check_file(path, rel))

        if not violations:
            return VerificationResult(
                passed=True,
                command="structural_linter",
                exit_code=0,
                summary=f"Structural lint passed ({len(py_files)} file(s) checked)",
                raw_output="OK",
            )

        raw = "\n".join(violations)
        return VerificationResult(
            passed=False,
            command="structural_linter",
            exit_code=1,
            summary=f"Structural lint failed: {len(violations)} violation(s)",
            raw_output=raw,
        )

    def _check_file(self, path: Path, rel: str) -> list[str]:
        issues: list[str] = []
        source = path.read_text(encoding="utf-8")
        lines = source.splitlines()

        # Правило 5: лимит размера файла для гигиены контекста
        if len(lines) > self.max_lines:
            issues.append(
                f"{rel}: {len(lines)} lines exceeds limit ({self.max_lines}). "
                "REMEDIATION: Split into smaller cohesive modules per CONSTITUTION.md #5."
            )

        # Правило 2: запрет time.time() для TTL
        if "time.time(" in source:
            issues.append(
                f"{rel}: uses time.time() for timing/TTL. "
                "REMEDIATION: Replace time.time() with time.monotonic() per CONSTITUTION.md #2."
            )

        try:
            tree = ast.parse(source, filename=rel)
        except SyntaxError as exc:
            issues.append(f"{rel}:{exc.lineno}: SyntaxError: {exc.msg}")
            return issues

        for node in ast.walk(tree):
            # Правило 3: запрет голого except:
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                issues.append(
                    f"{rel}:{node.lineno}: bare 'except:' block detected. "
                    "REMEDIATION: Catch a specific exception type per CONSTITUTION.md #3."
                )

            # Правило 4: аннотации типов у публичных методов и __init__
            if isinstance(node, ast.FunctionDef):
                is_public = not node.name.startswith("_") or node.name == "__init__"
                if not is_public:
                    continue
                if node.returns is None:
                    issues.append(
                        f"{rel}:{node.lineno}: function '{node.name}' missing return type annotation. "
                        "REMEDIATION: Add explicit return type annotation per CONSTITUTION.md #4."
                    )
                for arg in node.args.args:
                    if arg.arg in ("self", "cls"):
                        continue
                    if arg.annotation is None:
                        issues.append(
                            f"{rel}:{node.lineno}: parameter '{arg.arg}' in '{node.name}' missing type annotation. "
                            "REMEDIATION: Annotate all public method parameters per CONSTITUTION.md #4."
                        )

        return issues

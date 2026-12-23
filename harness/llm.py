from __future__ import annotations

import json
import re
import time
from typing import TypeVar

from openai import OpenAI
from pydantic import BaseModel, ValidationError

from harness.config import HarnessConfig
from harness.models import (
    ActResponse,
    DreamReport,
    InitialPlanResponse,
    PlannedTaskDraft,
    ReplanResponse,
    ReviewVerdict,
    ToolCallSpec,
)

T = TypeVar("T", bound=BaseModel)


class LLMClient:
    """Клиент OpenRouter (OpenAI-compatible) + детерминированный demo-провайдер."""

    def __init__(self, config: HarnessConfig) -> None:
        self.config = config
        self.tokens_used: int = 0
        self._demo_act_step: int = 0
        self._client: OpenAI | None = None

        if not config.demo_mode:
            if not config.api_key:
                raise ValueError(
                    "OPENROUTER_API_KEY не задан. Укажи ключ в .env или запусти с флагом --demo-mode."
                )
            self._client = OpenAI(
                api_key=config.api_key,
                base_url=config.base_url,
                default_headers={
                    "HTTP-Referer": config.site_url,
                    "X-Title": config.app_name,
                },
            )

    def complete_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        max_retries: int = 2,
    ) -> T:
        if self.config.demo_mode:
            time.sleep(0.9)  # Небольшая пауза, чтобы на экране читались переходы фаз
            return self._demo_response(response_model, user_prompt)

        assert self._client is not None
        schema_json = json.dumps(response_model.model_json_schema(), ensure_ascii=False)
        full_system = (
            f"{system_prompt}\n\n"
            "CRITICAL OUTPUT CONTRACT:\n"
            "Return ONLY a valid JSON object matching this JSON Schema. "
            "Do not wrap in markdown code fences or add extra commentary.\n"
            f"SCHEMA:\n{schema_json}"
        )

        messages: list[dict[str, str]] = [
            {"role": "system", "content": full_system},
            {"role": "user", "content": user_prompt},
        ]

        last_err: Exception | None = None
        for attempt in range(max_retries + 1):
            resp = self._client.chat.completions.create(
                model=self.config.model,
                messages=messages,  # type: ignore[arg-type]
                temperature=self.config.temperature,
            )
            if resp.usage and resp.usage.total_tokens:
                self.tokens_used += resp.usage.total_tokens

            raw_text = (resp.choices[0].message.content or "").strip()
            cleaned = self._extract_json(raw_text)

            try:
                return response_model.model_validate_json(cleaned)
            except (ValidationError, json.JSONDecodeError) as exc:
                last_err = exc
                messages.append({"role": "assistant", "content": raw_text})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Your previous output failed JSON/schema validation: {exc}\n"
                            "Return ONLY the corrected raw JSON object."
                        ),
                    }
                )

        raise RuntimeError(f"LLM failed to produce valid {response_model.__name__}: {last_err}")

    @staticmethod
    def _extract_json(text: str) -> str:
        # Убираем ```json ... ``` если модель всё-таки обернула ответ
        fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
        if fenced:
            return fenced.group(1)
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            return text[start : end + 1]
        return text

    def _demo_response(self, response_model: type[T], user_prompt: str) -> T:
        """Детерминированный сценарий для презентации без зависимости от сети/лимитов API."""
        self.tokens_used += 850

        if response_model is InitialPlanResponse:
            return InitialPlanResponse(
                rationale="Сначала изучим код и тесты, затем добавим базовое кэширование и проверим pytest.",
                tasks=[
                    PlannedTaskDraft(
                        id="T1",
                        title="Inspect sandbox files",
                        description="Прочитать app.py и test_app.py, понять текущую реализацию и требования.",
                        acceptance_criteria="Содержимое app.py и test_app.py изучено.",
                        depends_on=[],
                    ),
                    PlannedTaskDraft(
                        id="T2",
                        title="Add basic in-memory cache",
                        description="Добавить простой dict-кэш в PriceCalculator.calculate_total.",
                        acceptance_criteria="Повторный вызов calculate_total возвращает кэшированное значение.",
                        depends_on=["T1"],
                    ),
                    PlannedTaskDraft(
                        id="T3",
                        title="Final verification",
                        description="Прогнать pytest и убедиться, что все тесты зелёные.",
                        acceptance_criteria="pytest завершается с кодом 0.",
                        depends_on=["T2"],
                    ),
                ],
            )  # type: ignore[return-value]

        if response_model is ReplanResponse:
            return ReplanResponse(
                reason=(
                    "pytest упал: простой dict-кэш не учитывает TTL-инвалидацию и не валидирует "
                    "отрицательную цену. Отменяем T3 и вставляем задачи на TTL + валидацию."
                ),
                superseded_task_ids=["T3"],
                new_tasks=[
                    PlannedTaskDraft(
                        id="T4",
                        title="Implement TTL cache + price validation",
                        description=(
                            "Добавить валидацию (ValueError при base_price < 0 или tax_rate < 0) "
                            "и кэш с TTL через time.monotonic()."
                        ),
                        acceptance_criteria="Тесты на TTL-истечение и ValueError проходят.",
                        depends_on=["T1"],
                    ),
                    PlannedTaskDraft(
                        id="T5",
                        title="Verify full test suite",
                        description="Запустить pytest на всём наборе тестов.",
                        acceptance_criteria="Все тесты в test_app.py проходят без ошибок.",
                        depends_on=["T4"],
                    ),
                ],
            )  # type: ignore[return-value]

        if response_model is ActResponse:
            self._demo_act_step += 1

            # Шаг 1 (T1): читаем файлы и подгружаем нужный скилл
            if "id: T1" in user_prompt:
                return ActResponse(
                    thought="Прочитаю app.py и test_app.py и подгружу скилл ttl_caching для контекста.",
                    tool_calls=[
                        ToolCallSpec(tool="read_file", args={"path": "app.py"}),
                        ToolCallSpec(tool="read_file", args={"path": "test_app.py"}),
                        ToolCallSpec(tool="load_skill", args={"name": "ttl_caching"}),
                        ToolCallSpec(tool="load_skill", args={"name": "python_validation"})
                    ],
                    task_summary="Изучены app.py, test_app.py и подгружен скилл ttl_caching.",
                    run_verification=False,
                )  # type: ignore[return-value]

            # Шаг 2 (T2): наивная реализация кэша (намеренно уронит pytest и вызовет Replan)
            if "id: T2" in user_prompt:
                naive_code = (
                    "from __future__ import annotations\n\n\n"
                    "class PriceCalculator:\n"
                    "    def __init__(self, ttl_seconds: float = 5.0) -> None:\n"
                    "        self.ttl_seconds = ttl_seconds\n"
                    "        self._cache: dict[tuple[float, float], float] = {}\n"
                    "        self.compute_calls: int = 0\n\n"
                    "    def calculate_total(self, base_price: float, tax_rate: float) -> float:\n"
                    "        key = (base_price, tax_rate)\n"
                    "        if key in self._cache:\n"
                    "            return self._cache[key]\n"
                    "        self.compute_calls += 1\n"
                    "        result = round(base_price * (1.0 + tax_rate), 2)\n"
                    "        self._cache[key] = result\n"
                    "        return result\n"
                )
                return ActResponse(
                    thought="Добавлю простой словарь _cache в PriceCalculator и прогоню pytest.",
                    tool_calls=[
                        ToolCallSpec(tool="write_file", args={"path": "app.py", "content": naive_code}),
                    ],
                    task_summary="Добавлен базовый dict-кэш без TTL и валидации.",
                    run_verification=True,
                )  # type: ignore[return-value]

            # Шаг 3 (T4 после Replan): корректная реализация с TTL и валидацией
            if "id: T4" in user_prompt:
                fixed_code = (
                    "from __future__ import annotations\n\n"
                    "import time\n\n\n"
                    "class PriceCalculator:\n"
                    "    def __init__(self, ttl_seconds: float = 5.0) -> None:\n"
                    "        self.ttl_seconds = ttl_seconds\n"
                    "        self._cache: dict[tuple[float, float], tuple[float, float]] = {}\n"
                    "        self.compute_calls: int = 0\n\n"
                    "    def calculate_total(self, base_price: float, tax_rate: float) -> float:\n"
                    "        if base_price < 0:\n"
                    "            raise ValueError('base_price must be non-negative')\n"
                    "        if tax_rate < 0:\n"
                    "            raise ValueError('tax_rate must be non-negative')\n\n"
                    "        key = (base_price, tax_rate)\n"
                    "        now = time.monotonic()\n"
                    "        cached = self._cache.get(key)\n"
                    "        if cached is not None:\n"
                    "            value, expires_at = cached\n"
                    "            if now < expires_at:\n"
                    "                return value\n\n"
                    "        self.compute_calls += 1\n"
                    "        result = round(base_price * (1.0 + tax_rate), 2)\n"
                    "        self._cache[key] = (result, now + self.ttl_seconds)\n"
                    "        return result\n"
                )
                return ActResponse(
                    thought="Исправляю app.py: добавляю проверку отрицательных значений и TTL через time.monotonic().",
                    tool_calls=[
                        ToolCallSpec(tool="write_file", args={"path": "app.py", "content": fixed_code}),
                    ],
                    task_summary="Реализованы TTL-кэш (time.monotonic) и валидация входных аргументов.",
                    run_verification=True,
                )  # type: ignore[return-value]

            # Финальная проверка (T5)
            return ActResponse(
                thought="Запускаю финальную проверку pytest для подтверждения готовности.",
                tool_calls=[],
                task_summary="Все тесты пройдены, цель выполнена.",
                run_verification=True,
            )  # type: ignore[return-value]
        if response_model is ReviewVerdict:
            return ReviewVerdict(
                approved=True,
                summary="Adversarial review passed: TTL uses time.monotonic(), validation raises ValueError, types are annotated.",
                issues=[],
            )  # type: ignore[return-value]
        if response_model is DreamReport:
            return DreamReport(
                summary="Consolidated 1 replan cycle into reusable memory for future runs.",
                lessons=[
                    "Always load ttl_caching and python_validation skills before editing PriceCalculator.",
                    "Run pytest and StructuralLinter together so CONSTITUTION.md rules are enforced early.",
                ],
                recurring_mistakes=[
                    "Implementing plain dict cache without TTL expiration or negative input checks.",
                ],
            )  # type: ignore[return-value]
        raise ValueError(f"Unsupported demo response model: {response_model}")

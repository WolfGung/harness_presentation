# Agent Harness Demo (Goal -> Plan -> Act -> Verify -> Replan)

Минималистичный, но инженерно завершённый agentic harness на Python для демонстрации:
1. Детерминированного агентского контура (`Goal -> Plan -> Act -> Verify -> Replan`).
2. Динамического workflow: агент сам перестраивает план при падении `pytest` и фиксирует `PlanDiff`.
3. Организации агентской разработки без потери контекста (`Plan-as-State`, `Context Compression`, `trace.jsonl`, guardrails).

## Быстрый старт

```bash
pip install -e .
cp .env.example .env
# Впиши OPENROUTER_API_KEY в .env

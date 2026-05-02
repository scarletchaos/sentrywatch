import json
import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class AIClientError(Exception):
    """Base exception for AI client errors."""

    def __init__(self, message, is_transient=False):
        super().__init__(message)
        self.is_transient = is_transient


class DeepSeekClient:
    def __init__(self):
        self.api_key = settings.LLM_API_KEY
        self.model = settings.LLM_MODEL
        self.base_url = settings.LLM_BASE_URL
        self.headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def get_active_prompt_template(key="sentry_issue_analysis"):
        from .models import PromptTemplate

        try:
            return PromptTemplate.objects.get(key=key, is_active=True)
        except PromptTemplate.DoesNotExist:
            return None

    def build_prompt_context(self, payload: dict) -> dict:
        template = self.get_active_prompt_template()
        if template:
            system_prompt = template.system_prompt
            user_prompt = template.user_prompt_template.replace(
                "{{ payload_json }}", json.dumps(payload, indent=2)
            )
            prompt_version = template.version
        else:
            system_prompt = (
                "Ты эксперт по анализу ошибок Sentry. Анализируй предоставленные данные "
                "и возвращай ТОЛЬКО валидный JSON без markdown, без блоков кода "
                "и без лишнего текста. Все текстовые значения должны быть на русском языке."
            )
            schema = {
                "summary": "string - краткое описание ошибки (1-2 предложения)",
                "likely_cause": "string - наиболее вероятная причина (1-2 предложения)",
                "impact": "string - серьезность и масштаб (1-2 предложения)",
                "next_step": "string - рекомендуемое действие (1 предложение)",
                "confidence": "low|medium|high - уровень уверенности",
                "executive_summary": "string - обзор для нетехнических читателей (2-3 предложения)",
                "technical_root_cause": "string - детальное техническое объяснение (2-3 предложения)",
                "evidence": "list of strings - факты из данных, подтверждающие анализ (2-3 пункта)",
                "affected_scope": "string - какие части системы затронуты (1-2 предложения)",
                "recommended_fix": "string - конкретное исправление (2-3 предложения)",
                "verification_steps": "list of strings - шаги для проверки исправления (2-3 пункта)",
                "monitoring_checks": "list of strings - метрики или алерты для наблюдения (2-3 пункта)",
            }
            user_prompt = (
                "Проанализируй следующие данные об ошибке Sentry и верни JSON объект "
                "соответствующий этой схеме:\n\n"
                f"{json.dumps(schema, indent=2, ensure_ascii=False)}\n\n"
                "Требования:\n"
                "- Будь подробным и точным\n"
                "- Не выдумывай факты, которых нет в данных\n"
                "- Выражай неуверенность явно через поле confidence\n"
                "- Все текстовые значения должны быть на русском языке\n"
                "- Верни ТОЛЬКО валидный JSON, без markdown, без блоков кода, без лишнего текста\n\n"
                f"Данные Sentry:\n{json.dumps(payload, indent=2, ensure_ascii=False)}"
            )
            prompt_version = "builtin-v2"

        return {
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
            "prompt_version": prompt_version,
        }

    def analyze_issue(self, payload: dict) -> tuple[dict, str]:
        context = self.build_prompt_context(payload)
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": context["system_prompt"]},
                {"role": "user", "content": context["user_prompt"]},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.3,
            "max_tokens": 2400,
        }

        try:
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers=self.headers,
                json=body,
                timeout=90,
            )
            response.raise_for_status()
        except requests.exceptions.Timeout as exc:
            logger.error("AI request timed out (timeout=45s): %s", exc)
            raise AIClientError("Request failed: timeout", is_transient=True)
        except requests.exceptions.ConnectionError as exc:
            root = getattr(exc, "__cause__", None) or exc
            logger.error(
                "AI request connection error: %s (%s: %s)",
                exc,
                type(root).__name__,
                root,
            )
            raise AIClientError("Request failed: connection", is_transient=True)
        except requests.exceptions.HTTPError:
            logger.error("AI request HTTP error: %s", response.status_code)
            # Retry on 5xx, fail fast on 4xx
            is_transient = response.status_code >= 500
            raise AIClientError(f"HTTP {response.status_code}", is_transient=is_transient)

        try:
            raw_content = response.json()["choices"][0]["message"]["content"]
            result = json.loads(raw_content)
        except (json.JSONDecodeError, KeyError) as e:
            # Log diagnostic info before attempting recovery
            finish_reason = response.json().get("choices", [{}])[0].get("finish_reason", "unknown")
            content_preview = (raw_content[:500] + "...") if len(raw_content) > 500 else raw_content
            logger.warning(
                "JSON parse failed (finish_reason=%s, content_length=%d): %s. Preview: %s",
                finish_reason,
                len(raw_content),
                e,
                content_preview,
            )
            # Try extracting JSON from markdown fences or prose first
            extracted = self._extract_json(raw_content)
            if extracted is not None:
                result = extracted
            else:
                result = self._repair_json(context, raw_content)

        self._validate_schema(result)
        return result, context["prompt_version"]

    @staticmethod
    def _extract_json(raw_content: str) -> dict | None:
        """Try to extract valid JSON from markdown fences or raw text."""
        # 1. Try stripping markdown code fences
        stripped = raw_content.strip()
        if stripped.startswith("```"):
            # Remove first fence line
            lines = stripped.split("\n", 1)
            if len(lines) > 1:
                stripped = lines[1]
        if stripped.endswith("```"):
            stripped = stripped[:-3].strip()
        # 2. Find first '{' and last '}'
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None
        candidate = stripped[start : end + 1]
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            return None

    def _repair_json(self, context: dict, bad_content: str) -> dict:
        repair_body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": context["system_prompt"]},
                {
                    "role": "user",
                    "content": (
                        "The previous response was not valid JSON. "
                        "Here is the raw response content:\n\n"
                        f"{bad_content}\n\n"
                        "Return ONLY valid JSON matching the schema. "
                        "Fix any syntax errors, truncate gracefully if needed, "
                        "and ensure the output is pure JSON with no markdown or extra text."
                    ),
                },
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.3,
            "max_tokens": 2400,
        }

        try:
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers=self.headers,
                json=repair_body,
                timeout=90,
            )
            response.raise_for_status()
            raw_content = response.json()["choices"][0]["message"]["content"]
        except requests.exceptions.Timeout as exc:
            logger.error("JSON repair timed out: %s", exc)
            raise AIClientError("Repair failed: timeout", is_transient=True)
        except requests.exceptions.ConnectionError as exc:
            logger.error("JSON repair connection error: %s", exc)
            raise AIClientError("Repair failed: connection", is_transient=True)
        except requests.exceptions.HTTPError:
            logger.error("JSON repair HTTP error: %s", response.status_code)
            is_transient = response.status_code >= 500
            raise AIClientError(f"Repair HTTP {response.status_code}", is_transient=is_transient)
        except (KeyError, json.JSONDecodeError) as e:
            logger.error("JSON repair failed: %s", e)
            raise AIClientError("JSON parse failed after repair", is_transient=False)

        try:
            return json.loads(raw_content)
        except json.JSONDecodeError as e:
            logger.error("JSON repair parse failed: %s", e)
            raise AIClientError("JSON parse failed after repair", is_transient=False)

    def _validate_schema(self, result: dict) -> None:
        required_keys = {
            "summary",
            "likely_cause",
            "impact",
            "next_step",
            "confidence",
            "executive_summary",
            "technical_root_cause",
            "evidence",
            "affected_scope",
            "recommended_fix",
            "verification_steps",
            "monitoring_checks",
        }
        missing = required_keys - set(result.keys())
        if missing:
            raise AIClientError(f"Schema invalid: missing keys {missing}", is_transient=False)

        valid_confidence = {"low", "medium", "high"}
        if result.get("confidence") not in valid_confidence:
            raise AIClientError(
                f"Schema invalid: confidence must be one of {valid_confidence}, "
                f"got {result.get('confidence')!r}",
                is_transient=False,
            )

        # Validate list fields
        list_fields = {"evidence", "verification_steps", "monitoring_checks"}
        for key in list_fields:
            if not isinstance(result.get(key), list):
                raise AIClientError(f"Schema invalid: {key} must be a list", is_transient=False)

        # Validate string fields
        string_fields = {
            "executive_summary",
            "technical_root_cause",
            "affected_scope",
            "recommended_fix",
        }
        for key in string_fields:
            if not isinstance(result.get(key), str):
                raise AIClientError(f"Schema invalid: {key} must be a string", is_transient=False)

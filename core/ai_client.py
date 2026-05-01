import json
import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class AIClientError(Exception):
    pass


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
                "You are a helpful Sentry issue analyzer. Analyze the provided error data "
                "and return ONLY valid JSON with no markdown formatting, no code blocks, "
                "and no extra text."
            )
            schema = {
                "summary": "string - brief description of the error",
                "likely_cause": "string - most probable root cause",
                "impact": "string - severity and scope of the issue",
                "next_step": "string - recommended immediate action",
                "confidence": "low|medium|high - your certainty level",
            }
            user_prompt = (
                "Analyze the following Sentry error data and return a JSON object "
                "matching this exact schema:\n\n"
                f"{json.dumps(schema, indent=2)}\n\n"
                "Requirements:\n"
                "- Be concise and factual\n"
                "- Do not invent facts not present in the data\n"
                "- Express uncertainty explicitly using the confidence field\n"
                "- Return ONLY valid JSON, no markdown, no code blocks, no extra text\n\n"
                f"Sentry data:\n{json.dumps(payload, indent=2)}"
            )
            prompt_version = "builtin-v1"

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
            "max_tokens": 800,
        }

        try:
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers=self.headers,
                json=body,
                timeout=30,
            )
            response.raise_for_status()
        except requests.exceptions.Timeout:
            logger.error("AI request timed out")
            raise AIClientError("Request failed")
        except requests.exceptions.ConnectionError:
            logger.error("AI request connection error")
            raise AIClientError("Request failed")
        except requests.exceptions.HTTPError:
            logger.error("AI request HTTP error: %s", response.status_code)
            raise AIClientError(f"HTTP {response.status_code}")

        try:
            raw_content = response.json()["choices"][0]["message"]["content"]
            result = json.loads(raw_content)
        except (json.JSONDecodeError, KeyError) as e:
            logger.warning("JSON parse failed, attempting repair: %s", e)
            result = self._repair_json(context, raw_content if "raw_content" in dir() else "")

        self._validate_schema(result)
        return result, context["prompt_version"]

    def _repair_json(self, context: dict, bad_content: str) -> dict:
        repair_body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": context["system_prompt"]},
                {
                    "role": "user",
                    "content": context["user_prompt"],
                },
                {
                    "role": "user",
                    "content": (
                        "The previous response was not valid JSON. "
                        "Return ONLY valid JSON matching the schema."
                    ),
                },
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.3,
            "max_tokens": 800,
        }

        try:
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers=self.headers,
                json=repair_body,
                timeout=30,
            )
            response.raise_for_status()
            raw_content = response.json()["choices"][0]["message"]["content"]
            return json.loads(raw_content)
        except (requests.exceptions.RequestException, json.JSONDecodeError, KeyError) as e:
            logger.error("JSON repair failed: %s", e)
            raise AIClientError("JSON parse failed after repair")

    def _validate_schema(self, result: dict) -> None:
        required_keys = {"summary", "likely_cause", "impact", "next_step", "confidence"}
        missing = required_keys - set(result.keys())
        if missing:
            raise AIClientError(f"Schema invalid: missing keys {missing}")

        valid_confidence = {"low", "medium", "high"}
        if result.get("confidence") not in valid_confidence:
            raise AIClientError(
                f"Schema invalid: confidence must be one of {valid_confidence}, "
                f"got {result.get('confidence')!r}"
            )

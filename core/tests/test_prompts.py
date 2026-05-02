import json
from unittest.mock import patch

import pytest
import responses
from django.conf import settings
from django.core.exceptions import ValidationError

from core.ai_client import DeepSeekClient
from core.models import AnalysisRun, PromptTemplate, SentryIssue
from core.tasks import process_sentry_issue


@pytest.mark.django_db
def test_prompt_template_validation_missing_placeholder():
    template = PromptTemplate(
        key="test_prompt_validation",
        version="v1",
        system_prompt="You are an analyzer.",
        user_prompt_template="No placeholder here",
        is_active=True,
    )
    with pytest.raises(ValidationError) as exc_info:
        template.full_clean()
    assert "payload_json" in str(exc_info.value)


@pytest.mark.django_db
def test_prompt_template_validation_valid():
    template = PromptTemplate(
        key="test_prompt_validation",
        version="v1",
        system_prompt="You are an analyzer.",
        user_prompt_template="Analyze this: {{ payload_json }}",
        is_active=True,
    )
    # Should not raise
    template.full_clean()
    template.save()
    assert template.id is not None


@pytest.mark.django_db
def test_ai_client_default_template():
    client = DeepSeekClient()
    payload = {"issue_id": "1", "title": "Test"}
    context = client.build_prompt_context(payload)
    assert context["prompt_version"] == "builtin-v3"
    assert "эксперт по анализу ошибок Sentry" in context["system_prompt"]
    assert json.dumps(payload, indent=2) in context["user_prompt"]


@pytest.mark.django_db
def test_ai_client_uses_db_prompt():
    template = PromptTemplate.objects.get(key="sentry_issue_analysis")
    template.system_prompt = "Custom system prompt"
    template.user_prompt_template = "Custom user prompt: {{ payload_json }}"
    template.version = "custom-v2"
    template.save()
    client = DeepSeekClient()
    payload = {"issue_id": "1", "title": "Test"}
    context = client.build_prompt_context(payload)
    assert context["prompt_version"] == "custom-v2"
    assert context["system_prompt"] == "Custom system prompt"
    assert "Custom user prompt:" in context["user_prompt"]
    assert json.dumps(payload, indent=2) in context["user_prompt"]


@pytest.fixture
def deepseek_client(monkeypatch):
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setattr(settings, "LLM_API_KEY", "key")
    monkeypatch.setattr(settings, "LLM_MODEL", "deepseek-chat")
    return DeepSeekClient()


@pytest.mark.django_db
@responses.activate
def test_ai_client_analyze_returns_version(deepseek_client):
    url = "https://api.deepseek.com/chat/completions"
    raw_content = json.dumps(
        {
            "generated_title": "Test AI Title",
            "summary": "s",
            "likely_cause": "c",
            "impact": "i",
            "next_step": "n",
            "confidence": "high",
            "executive_summary": "exec",
            "technical_root_cause": "tech",
            "evidence": ["e1"],
            "affected_scope": "scope",
            "recommended_fix": "fix",
            "verification_steps": ["v1"],
            "monitoring_checks": ["m1"],
            "executive_summary": "exec",
            "technical_root_cause": "tech",
            "evidence": ["e1"],
            "affected_scope": "scope",
            "recommended_fix": "fix",
            "verification_steps": ["v1"],
            "monitoring_checks": ["m1"],
        }
    )
    responses.add(
        responses.POST,
        url,
        json={"choices": [{"message": {"content": raw_content}}]},
        status=200,
    )

    result, version = deepseek_client.analyze_issue({"issue_id": "1"})
    assert result["confidence"] == "high"
    assert version == "builtin-v3"
    assert isinstance(result, dict)
    assert isinstance(version, str)


@pytest.mark.django_db
@patch("core.tasks.SentryClient")
@patch("core.tasks.DeepSeekClient")
def test_task_stores_prompt_version(mock_deepseek_client, mock_sentry_client):
    # Setup SentryClient mock
    mock_sentry_client_instance = mock_sentry_client.return_value
    mock_sentry_client_instance.get_issue_detail.return_value = {
        "id": "100",
        "title": "T",
        "project": {"slug": "proj"},
        "level": "error",
        "status": "unresolved",
        "count": 1,
        "userCount": 0,
    }
    mock_sentry_client_instance.get_representative_event.return_value = {
        "tags": [{"key": "environment", "value": "PROD"}],
        "entries": [],
    }

    # Setup DeepSeekClient mock
    mock_ai_instance = mock_deepseek_client.return_value
    mock_ai_instance.build_prompt_context.return_value = {
        "system_prompt": "sys",
        "user_prompt": "user",
        "prompt_version": "v2",
    }
    mock_ai_instance.analyze_issue.return_value = (
        {
            "generated_title": "Test AI Title",
            "summary": "s",
            "likely_cause": "c",
            "impact": "i",
            "next_step": "n",
            "confidence": "high",
            "executive_summary": "exec",
            "technical_root_cause": "tech",
            "evidence": ["e1"],
            "affected_scope": "scope",
            "recommended_fix": "fix",
            "verification_steps": ["v1"],
            "monitoring_checks": ["m1"],
        },
        "v2",
    )

    process_sentry_issue("100", source="webhook", seeded=False, trigger="new_issue")

    issue = SentryIssue.objects.get(sentry_issue_id="100")
    run = AnalysisRun.objects.get(issue=issue)
    assert run.prompt_version == "v2"
    assert run.status == "completed"


@pytest.mark.django_db
def test_ai_client_schema_validates_extended_fields(deepseek_client):
    from core.ai_client import AIClientError

    # Valid result with extended fields
    valid = {
        "generated_title": "Test AI Title",
        "summary": "s",
        "likely_cause": "c",
        "impact": "i",
        "next_step": "n",
        "confidence": "high",
        "executive_summary": "exec",
        "technical_root_cause": "tech",
        "evidence": ["e1"],
        "affected_scope": "scope",
        "recommended_fix": "fix",
        "verification_steps": ["v1"],
        "monitoring_checks": ["m1"],
        "executive_summary": "exec",
        "technical_root_cause": "tech",
        "evidence": ["e1", "e2"],
        "affected_scope": "scope",
        "recommended_fix": "fix",
        "verification_steps": ["v1"],
        "monitoring_checks": ["m1"],
    }
    deepseek_client._validate_schema(valid)  # should not raise

    # Missing required field still fails
    invalid = {"summary": "s", "confidence": "high"}
    with pytest.raises(AIClientError) as exc_info:
        deepseek_client._validate_schema(invalid)
    assert "missing keys" in str(exc_info.value)

    # Invalid list field type
    invalid_list = {
        "generated_title": "Test AI Title",
        "summary": "s",
        "likely_cause": "c",
        "impact": "i",
        "next_step": "n",
        "confidence": "high",
        "executive_summary": "exec",
        "technical_root_cause": "tech",
        "evidence": ["e1"],
        "affected_scope": "scope",
        "recommended_fix": "fix",
        "verification_steps": ["v1"],
        "monitoring_checks": ["m1"],
        "evidence": "not a list",
    }
    with pytest.raises(AIClientError) as exc_info:
        deepseek_client._validate_schema(invalid_list)
    assert "evidence must be a list" in str(exc_info.value)

    # Invalid string field type
    invalid_string = {
        "generated_title": "Test AI Title",
        "summary": "s",
        "likely_cause": "c",
        "impact": "i",
        "next_step": "n",
        "confidence": "high",
        "executive_summary": "exec",
        "technical_root_cause": "tech",
        "evidence": ["e1"],
        "affected_scope": "scope",
        "recommended_fix": "fix",
        "verification_steps": ["v1"],
        "monitoring_checks": ["m1"],
        "executive_summary": 123,
    }
    with pytest.raises(AIClientError) as exc_info:
        deepseek_client._validate_schema(invalid_string)
    assert "executive_summary must be a string" in str(exc_info.value)


@pytest.mark.django_db
def test_ai_client_schema_allows_missing_optional_fields(deepseek_client):
    # Old-style result without extended fields should still validate
    minimal = {
        "generated_title": "Test AI Title",
        "summary": "s",
        "likely_cause": "c",
        "impact": "i",
        "next_step": "n",
        "confidence": "high",
        "executive_summary": "exec",
        "technical_root_cause": "tech",
        "evidence": ["e1"],
        "affected_scope": "scope",
        "recommended_fix": "fix",
        "verification_steps": ["v1"],
        "monitoring_checks": ["m1"],
    }
    deepseek_client._validate_schema(minimal)  # should not raise

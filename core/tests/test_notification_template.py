import pytest
from django.core.exceptions import ValidationError

from core.models import NotificationTemplate


@pytest.mark.django_db
def test_notification_template_validation_required_placeholders():
    template = NotificationTemplate(
        key="test_notification_validation",
        version="v1",
        body_template="{{ title }} only",
        is_active=True,
    )
    with pytest.raises(ValidationError) as exc_info:
        template.clean()
    assert "likely_cause" in str(exc_info.value)


@pytest.mark.django_db
def test_notification_template_validation_unknown_placeholder():
    template = NotificationTemplate(
        key="test_notification_validation",
        version="v1",
        body_template="{{ title }} {{ likely_cause }} {{ unknown_var }}",
        is_active=True,
    )
    with pytest.raises(ValidationError) as exc_info:
        template.clean()
    assert "unknown_var" in str(exc_info.value)


@pytest.mark.django_db
def test_notification_template_validation_valid():
    template = NotificationTemplate(
        key="test_notification_validation",
        version="v1",
        body_template="{{ title }} {{ likely_cause }} {{ impact }}",
        is_active=True,
    )
    # Should not raise
    template.clean()


@pytest.mark.django_db
def test_notification_template_validation_generated_title():
    template = NotificationTemplate(
        key="test_notification_validation",
        version="v1",
        body_template="{{ generated_title }} {{ likely_cause }}",
        is_active=True,
    )
    # Should not raise
    template.clean()


@pytest.mark.django_db
def test_notification_template_validation_no_title_or_generated_title():
    template = NotificationTemplate(
        key="test_notification_validation",
        version="v1",
        body_template="{{ likely_cause }} only",
        is_active=True,
    )
    with pytest.raises(ValidationError) as exc_info:
        template.clean()
    assert "generated_title" in str(exc_info.value) or "title" in str(exc_info.value)


@pytest.mark.django_db
def test_notification_template_active_uniqueness():
    NotificationTemplate.objects.create(
        key="test_notification_validation",
        version="v1",
        body_template="{{ title }} {{ likely_cause }}",
        is_active=True,
    )
    with pytest.raises(Exception):  # IntegrityError or ValidationError
        NotificationTemplate.objects.create(
            key="test_notification_validation",
            version="v2",
            body_template="{{ title }} {{ likely_cause }}",
            is_active=True,
        )

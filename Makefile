init:
	uv venv && uv sync --all-extras && uv run pre-commit install --overwrite

runserver:
	python manage.py runserver

runserver_debug:
	python -O -m debugpy --listen 127.0.0.1:5678 manage.py runserver

test:
	python manage.py test --parallel

test_pattern:
	python manage.py test $(PATTERN)

test_debug:
	python -O -m debugpy --wait-for-client --listen 127.0.0.1:5678 manage.py test $(PATTERN)

bot_debug:
	python manage.py runserver & python manage.py runbotpolling

celery:
	uv run celery -A config worker -l info


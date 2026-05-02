release: python manage.py migrate
web: gunicorn --bind 0.0.0.0:$PORT config.wsgi
worker: celery -A config worker -l info

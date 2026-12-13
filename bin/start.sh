#!/bin/sh
# Container start: apply migrations, import the old JSON log once, then serve.
set -e

python manage.py migrate --noinput
python manage.py import_prediction_log || echo "Legacy prediction import skipped"

# Render (and most hosts) pass the port in $PORT; 8080 matches the old default
exec gunicorn --bind "0.0.0.0:${PORT:-8080}" --workers "${WEB_CONCURRENCY:-2}" --timeout 120 config.wsgi:application

#!/usr/bin/env bash
set -eu
python manage.py migrate --noinput
exec gunicorn bicf.wsgi:application --bind "0.0.0.0:$PORT" --workers 1 --threads 4 --timeout 90 --access-logformat '%(m)s %(s)s %(L)s'


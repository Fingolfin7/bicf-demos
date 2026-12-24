#!/usr/bin/env bash
set -eu
python manage.py migrate --noinput
python manage.py seed_friday
python manage.py update_privacy_page
# Retention fallback in case the hourly tick is late; a failure must not keep the site down.
python manage.py privacy_cleanup --startup || echo "Startup retention failed; the hourly tick will retry." >&2
exec gunicorn bicf.wsgi:application --bind "0.0.0.0:$PORT" --workers 1 --threads 4 --timeout 90 --access-logformat '%(m)s %(s)s %(L)s'


#!/usr/bin/env bash
set -eu
pip install -q -r requirements.txt
python manage.py collectstatic --noinput --verbosity 0

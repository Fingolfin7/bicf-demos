#!/usr/bin/env bash
set -eu
npm ci --include=dev --ignore-scripts --no-audit --no-fund
npm run build
pip install -q -r requirements.txt
python manage.py collectstatic --noinput --verbosity 0


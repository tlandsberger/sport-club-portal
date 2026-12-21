#!/bin/sh
# Start des Containers: bei offenen Migrationen erst ein Backup, dann migrieren, ggf. ersten Vereinsadministrator einladen, dann Gunicorn.
set -e
python manage.py backup_before_migrate
python manage.py migrate --noinput
python manage.py bootstrap_admin
exec gunicorn portal.wsgi:application --config gunicorn.conf.py

#!/bin/sh
# Start des Containers: bei offenen Migrationen erst ein Backup, dann migrieren, ohne Benutzer einen neuen
# Einrichtungscode erzeugen (steht über das Logging im Container-Log), dann Gunicorn.
set -e
python manage.py backup_before_migrate
python manage.py migrate --noinput
python manage.py setup_code > /dev/null
exec gunicorn portal.wsgi:application --config gunicorn.conf.py

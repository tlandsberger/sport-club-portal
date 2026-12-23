# Gunicorn: ein Worker mit Threads (SQLite, kleiner Verein), dazu der Zeitplaner für nächtliche Aufgaben.
bind = "0.0.0.0:8000"
workers = 1
threads = 8
worker_class = "gthread"
timeout = 60
accesslog = "-"
forwarded_allow_ips = "*"


def post_worker_init(worker):
    import os

    from portal.core import restart, scheduler

    # Nur so weiß das Portal, dass es unter Gunicorn läuft und wem es SIGHUP schicken darf (portal/core/restart.py).
    os.environ[restart.MASTER_PID_ENV] = str(worker.ppid)

    scheduler.start()

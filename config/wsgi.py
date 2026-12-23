"""
WSGI config for config project.

It exposes the WSGI callable as a module-level variable named ``application``.
Migrations and optional demo seeding are run by build.sh / release commands,
never inside Gunicorn worker startup (avoids multi-worker DB locks & races).
"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

application = get_wsgi_application()

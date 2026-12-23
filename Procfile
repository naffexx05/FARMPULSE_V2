web: python manage.py migrate --noinput && gunicorn config.wsgi:application --workers 2 --timeout 60 --log-file -

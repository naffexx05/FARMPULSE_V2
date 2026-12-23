#!/usr/bin/env bash
# Exit immediately on any error
set -o errexit

# Install Python dependencies
pip install -r requirements.txt

# Apply database migrations
python manage.py migrate --noinput

# Only seed demonstration datasets when explicitly opted in
if [ "${SEED_DEMO_DATA:-false}" = "true" ]; then
  python seed_miriam_chiphaka.py
  python seed_naffe.py
  python seed_ten_farmers.py
fi

# Collect static assets for WhiteNoise
python manage.py collectstatic --no-input

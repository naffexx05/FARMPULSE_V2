"""
Shared security helpers for FarmPulse Malawi:
- CSV formula-injection neutralization
- Safe redirect validation (prevents open redirects)
- Lightweight cache-backed rate limiting
"""

from django.core.cache import cache
from django.utils.http import url_has_allowed_host_and_scheme


def csv_safe(value):
    """Prefix cells starting with formula triggers to prevent spreadsheet injection."""
    if value is None:
        return ''
    text = str(value)
    if text and text[0] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + text
    return text


def safe_redirect_url(request, candidate, fallback='/'):
    """Return candidate URL only if it points to the same host and safe scheme."""
    if candidate and isinstance(candidate, str):
        candidate = candidate.strip()
        if url_has_allowed_host_and_scheme(
            url=candidate,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return candidate
    return fallback


def get_client_ip(request):
    """Return client IP safely for rate-limiting keys."""
    xff = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if xff:
        # Take the leftmost hop provided by the upstream proxy
        ip = xff.split(',')[0].strip()
        if ip:
            return ip
    return request.META.get('REMOTE_ADDR', 'unknown')


def _rate_key(bucket, identifier):
    safe_id = ''.join(ch for ch in str(identifier) if ch.isalnum() or ch in '._-:')[:80]
    return f"fp_rl:{bucket}:{safe_id}"


def is_rate_limited(bucket, identifier, max_attempts, window_seconds=300):
    """Return True if attempts for (bucket, identifier) reached max_attempts."""
    count = cache.get(_rate_key(bucket, identifier), 0)
    return count >= max_attempts


def record_rate_hit(bucket, identifier, window_seconds=300):
    """Increment rate-limit counter for (bucket, identifier) and return new count."""
    key = _rate_key(bucket, identifier)
    count = cache.get(key)
    if count is None:
        cache.set(key, 1, timeout=window_seconds)
        return 1
    try:
        return cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=window_seconds)
        return 1


def reset_rate_limit(bucket, identifier):
    """Clear rate-limit counter after a successful action (e.g. valid login)."""
    cache.delete(_rate_key(bucket, identifier))

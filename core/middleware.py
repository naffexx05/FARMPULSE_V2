"""
Security response headers middleware for FarmPulse Malawi.
Hardens every HTTP response against MIME-sniffing, clickjacking,
plugin/base-tag injection, cross-origin form hijacking, and referrer leaks.
"""


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        response.setdefault('X-Content-Type-Options', 'nosniff')
        response.setdefault('X-Frame-Options', 'DENY')
        response.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        response.setdefault(
            'Permissions-Policy',
            'camera=(), microphone=(), geolocation=(self), payment=(), usb=()',
        )
        response.setdefault('Cross-Origin-Opener-Policy', 'same-origin')
        # Baseline CSP that blocks plugin injection, <base> hijacking, framing,
        # and cross-origin form submission while keeping existing inline styles/CDNs intact.
        response.setdefault(
            'Content-Security-Policy',
            "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self';",
        )
        # Prevent caching of authenticated sensitive pages by shared browsers/proxies.
        if getattr(request, 'user', None) is not None and request.user.is_authenticated:
            response.setdefault('Cache-Control', 'private, no-store')

        return response

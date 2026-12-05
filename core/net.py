def client_ip(request):
    """Return the visitor's real IP address.

    The planner is reached only through the Hub's Caddy, which sets X-Real-IP to the
    visitor's address ({client_ip}: Cloudflare's CF-Connecting-IP, believed only from
    Cloudflare's own addresses), replacing any X-Real-IP a browser sent.
    """
    return request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR")

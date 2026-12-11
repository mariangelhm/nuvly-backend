"""Use the configured public origin for URLs behind TLS-terminating hosting."""

from urllib.parse import urlsplit


class PublicOriginMiddleware:
    def __init__(self, app, *, origin):
        self.app = app
        self.origin = urlsplit(origin)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            # Do not infer a public URL from user-controlled Host/forwarded headers.
            # Client IP and Origin remain untouched for authentication/rate limits.
            headers = [(key, value) for key, value in scope.get("headers", []) if key.lower() != b"host"]
            scope.update(
                scheme=self.origin.scheme,
                server=(self.origin.hostname, self.origin.port or 443),
                headers=[*headers, (b"host", self.origin.netloc.encode("idna"))],
            )
        await self.app(scope, receive, send)

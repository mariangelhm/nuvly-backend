"""Request correlation without retaining URLs, query strings or user data."""

import logging
from contextvars import ContextVar
from uuid import uuid4

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
logger = logging.getLogger(__name__)


class RequestContextMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        identifier = uuid4().hex
        scope["nuvly_request_id"] = identifier
        context = request_id.set(identifier)
        response_status = 500

        async def correlated_send(message):
            nonlocal response_status
            if message["type"] == "http.response.start":
                response_status = message["status"]
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"x-request-id"]
                message = {**message, "headers": [*headers, (b"x-request-id", identifier.encode())]}
            await send(message)

        try:
            await self.app(scope, receive, correlated_send)
        finally:
            route = getattr(scope.get("route"), "path", "unmatched")
            logger.info(
                "HTTP request completed",
                extra={"method": scope.get("method"), "route": route, "http_status": response_status},
            )
            request_id.reset(context)

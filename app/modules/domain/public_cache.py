"""Conditional transfers only after current publication/visibility checks succeed."""

from hashlib import sha256

from fastapi import Response


def conditional_public_snapshot(request, response, record):
    identity = f"{request.base_url}|{record.get('id')}|{record.get('version')}"
    tag = 'W/"' + sha256(identity.encode()).hexdigest() + '"'
    headers = {"ETag": tag, "Cache-Control": "public, max-age=0, must-revalidate"}
    matches = [value.strip() for value in request.headers.get("if-none-match", "").split(",")]
    if tag in matches or "*" in matches:
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return record

"""Loopback-only E2E backend: real app/routes/services, fake DB/gateway/mail.

Run only from the browser suite. All uploads and static files live in a unique
temporary directory; no application .env, production database or SMTP is used.
"""

import argparse
import json
import os
import socket
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--frontend-origin", required=True)
    parser.add_argument("--seed", type=Path, required=True)
    parser.add_argument("--cookie-transport", choices=("native", "firebase"), default="native")
    args = parser.parse_args()
    if not args.frontend_origin.startswith("http://127.0.0.1:"):
        parser.error("Only a loopback frontend is supported")
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "tests")]
    sys.dont_write_bytecode = True
    seed = json.loads(args.seed.read_text(encoding="utf-8"))
    with TemporaryDirectory(prefix="nuvly-commercial-e2e-") as temporary:
        previous = Path.cwd()
        os.chdir(temporary)
        os.environ.update(
            APP_ENV="test",
            AUTH_COOKIE_TRANSPORT=args.cookie_transport,
            LOG_FORMAT="text",
            MONGODB_URI="mongodb://127.0.0.1:1",
            MONGODB_DB_NAME="isolated_e2e",
            CORS_ORIGINS=args.frontend_origin,
            FRONTEND_PUBLIC_BASE_URL=args.frontend_origin,
            PAYMENTS_ENVIRONMENT="integration",
            PAYMENTS_PRODUCTION_ENABLED="false",
            SMTP_HOST="",
            SMTP_PASSWORD="",
            SMTP_USERNAME="",
            SMTP_FROM_EMAIL="",
            MERCADOPAGO_TEST_ACCESS_TOKEN="",
            MERCADOPAGO_TEST_WEBHOOK_SECRET="",
            GOOGLE_CLIENT_ID="",
            MEDIA_STORAGE_ROOT=str(Path(temporary) / "uploads"),
            MEDIA_STORAGE_BACKEND="filesystem",
            MEDIA_STORAGE_DURABLE="false",
        )
        original_connect = socket.socket.connect

        def loopback_only(sock, address):
            if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
                return original_connect(sock, address)
            raise RuntimeError("External connections are disabled in commercial E2E tests")

        socket.socket.connect = loopback_only
        try:
            import pytest
            import uvicorn
            from commercial_journey_support import build_journey
            from fastapi import Request
            from fastapi.responses import RedirectResponse

            import app.main as application
            from app.modules.domain.schemas import WebsiteTemplateCreate

            with pytest.MonkeyPatch.context() as patch:
                state = build_journey(patch, Path(temporary), args.frontend_origin)
                records = seed if isinstance(seed, list) else [seed]
                templates = []
                for record in records:
                    # Isolated commercial fixtures only; no source classifications change.
                    record.setdefault("metadata", {})["catalogVisible"] = True
                    # Explicit synthetic approval for the isolated purchase fixture.
                    record["metadata"]["approvalStatus"] = "visual_approved"
                    created = state.templates.create(WebsiteTemplateCreate.model_validate(record))
                    state.templates.publish(created["id"])
                    templates.append(created)
                template = templates[0]
                server = uvicorn.Server(
                    uvicorn.Config(
                        application.app,
                        host="127.0.0.1",
                        port=args.port,
                        lifespan="off",
                        access_log=False,
                        log_level="warning",
                    )
                )

                @application.app.get("/__journey__/ready")
                def ready():
                    return {
                        "fixture": True,
                        "templateId": template["id"],
                        "templateSlug": template["slug"],
                        "storage": "in-memory",
                        "payments": "simulated",
                    }

                @application.app.post("/__journey__/gateway/{payment_id}/{status}")
                def gateway_state(payment_id: str, status: str):
                    if status not in {"pending", "paid", "failed"}:
                        return {"ok": False}
                    payment = state.payment._payment(payment_id)
                    state.payment.gateway_states[payment["gatewayToken"]] = status
                    return {"ok": True}

                @application.app.post("/__journey__/gateway-return/{payment_id}/{status}")
                def gateway_return(payment_id: str, status: str):
                    gateway_state(payment_id, status)
                    payment = state.payment._payment(payment_id)
                    return RedirectResponse(
                        f"{args.frontend_origin}/api/payments/return/transbank/{payment_id}?token_ws={payment['gatewayToken']}",
                        status_code=303,
                    )

                @application.app.post("/__journey__/shutdown")
                def shutdown():
                    server.should_exit = True
                    return {"ok": True}

                @application.app.post("/api/__journey__/expire")
                async def expire(request: Request):
                    # Expire only this isolated fixture's current customer session.
                    from app.modules.auth.browser_session import cookie_token

                    token = cookie_token(request)
                    if not token:
                        from fastapi import HTTPException

                        raise HTTPException(401, "Fixture session cookie is required")
                    state.auth.get_user_from_token(token)
                    state.auth.logout(token)
                    return {"expired": True}

                print(json.dumps({"ready": True, "port": args.port}), flush=True)
                server.run()
        finally:
            socket.socket.connect = original_connect
            os.chdir(previous)


if __name__ == "__main__":
    main()

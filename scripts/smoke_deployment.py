"""Read-only smoke checks. No login, writes, payments, mail or infrastructure changes."""

import argparse
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend-origin", required=True)
    parser.add_argument("--backend-origin")
    parser.add_argument("--website-slug")
    parser.add_argument("--invitation-slug")
    parser.add_argument("--allow-local-http", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.operations.deployment_smoke import run

    try:
        result = run(
            args.frontend_origin,
            args.backend_origin,
            allow_local_http=args.allow_local_http,
            website=args.website_slug,
            invitation=args.invitation_slug,
        )
    except Exception as error:
        result = {"passed": False, "errorType": type(error).__name__}
    print(json.dumps(result))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

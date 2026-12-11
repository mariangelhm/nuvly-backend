"""Bounded offline API, document and media lab; synthetic repositories, never MongoDB capacity.

Outputs JSON to stdout only. Uses the real app, validation, auth and services.
No network or persistent application files; all writes are disposable fixtures.
"""

import inspect
import json
import logging
import math
import os
import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import chdir
from copy import deepcopy
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter


def main():
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "tests")]
    sys.dont_write_bytecode = True
    os.environ.update(
        APP_ENV="test",
        MONGODB_URI="mongodb://127.0.0.1:1",
        MONGODB_DB_NAME="offline_performance",
        SMTP_HOST="",
        SMTP_FROM_EMAIL="",
        PAYMENTS_ENVIRONMENT="integration",
        PAYMENTS_PRODUCTION_ENABLED="false",
        MEDIA_STORAGE_BACKEND="filesystem",
        MEDIA_STORAGE_DURABLE="false",
    )
    original_connect = socket.socket.connect

    def deny_network(sock, address):
        caller = inspect.currentframe().f_back
        if caller.f_code.co_name == "_fallback_socketpair" and address[0] == "127.0.0.1":
            return original_connect(sock, address)
        raise RuntimeError("Network disabled in local performance lab")

    socket.socket.connect = deny_network
    previous = Path.cwd()
    try:
        with TemporaryDirectory(prefix="nuvly-perf-") as temporary, chdir(temporary):
            import pytest
            from bson import BSON
            from commercial_journey_support import build_journey
            from test_collection_contracts import block as collection_block
            from test_commercial_journey import Session, create_web, pay
            from test_media_library import image
            from test_security_phase1 import exchange

            import app.main as application
            from app.modules.media.processing import image_variants

            logging.disable(logging.CRITICAL)
            with pytest.MonkeyPatch.context() as patch:
                state = build_journey(patch, Path(temporary), "https://front.test")
                state.app = application.app
                state.admin = Session(state.app, "admin", internal=True)
                state.a = Session(state.app, "owner-a")
                template, project = create_web(state)
                project = state.a.request(
                    "PUT",
                    "/api/customer/websites/" + project["id"],
                    {
                        "title": "Synthetic performance",
                        "publicSlug": "synthetic-performance",
                        "expectedUpdatedAt": project["updatedAt"],
                    },
                )
                pay(state, project)
                path = "/api/customer/websites/" + project["id"]
                public_path = "/api/public/websites/" + project["publicSlug"]

                def measure(name, method, endpoint, headers=None, body=None, samples=30, concurrency=1):
                    def sample(_):
                        request_body = body() if callable(body) else body
                        started = perf_counter()
                        status, _, payload = exchange(state.app, method, endpoint, headers, request_body)
                        elapsed = (perf_counter() - started) * 1000
                        if status >= 400:
                            raise AssertionError((name, status, payload))
                        return elapsed, len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())

                    with ThreadPoolExecutor(max_workers=concurrency) as pool:
                        results = list(pool.map(sample, range(samples)))
                    times = sorted(row[0] for row in results)
                    print(
                        json.dumps(
                            {
                                "mode": "offline-asgi-synthetic-repository",
                                "case": name,
                                "samples": samples,
                                "concurrency": concurrency,
                                "errors": 0,
                                "client_in_process_median_ms": median(times),
                                "p95_ms": times[math.ceil(len(times) * 0.95) - 1] if samples >= 20 else None,
                                "response_json_bytes": results[-1][1],
                                "note": "Includes ASGI and client serialization; not isolated service time, network or MongoDB latency.",
                            }
                        ),
                        flush=True,
                    )

                for name, endpoint, headers in [
                    ("auth-session", "/api/auth/me", state.a.headers),
                    ("catalog", "/api/public/website-templates", None),
                    ("template", "/api/studio/website-templates/" + template["id"], state.admin.headers),
                    ("site", path, state.a.headers),
                    ("media-page", "/api/media/assets?limit=24", state.a.headers),
                    ("public", public_path, None),
                ]:
                    measure(name, "GET", endpoint, headers)
                measure("public-read-concurrent", "GET", public_path, samples=40, concurrency=4)
                sizes = []
                for index in range(10):
                    current = state.a.request("GET", path)
                    measure(
                        "save-" + str(index),
                        "PUT",
                        path,
                        state.a.headers,
                        {
                            "title": "Synthetic stable title",
                            "saveAsDraft": True,
                            "expectedUpdatedAt": current["updatedAt"],
                        },
                        samples=1,
                    )
                    stored = state.a.request("GET", path)
                    sizes.append((len(json.dumps(stored).encode()), len(BSON.encode(stored))))
                measure("republish", "POST", path + "/publish", state.a.headers, samples=10)
                print(
                    json.dumps(
                        {
                            "case": "repeated-save-document-growth",
                            "saves": 10,
                            "json_bytes": [row[0] for row in sizes],
                            "bson_bytes": [row[1] for row in sizes],
                            "stable": len(set(sizes)) == 1,
                        }
                    ),
                    flush=True,
                )
                assert len(set(sizes)) == 1, "Repeated identical saves grew the document"
                for count in [10, 50, 100, 500, 1000]:
                    block = collection_block("services")
                    block["props"]["collections"]["itemsText"] = {
                        "version": 1,
                        "categories": [],
                        "legacy": {"raw": "Synthetic retained legacy origin"},
                        "items": [
                            {
                                "id": f"item-{i}",
                                "order": i,
                                "enabled": True,
                                "title": "Synthetic",
                                "description": "Service",
                                "media": {"alt": "Synthetic", "url": ""},
                            }
                            for i in range(count)
                        ],
                    }

                    def save_body():
                        current = state.a.request("GET", path)
                        return {
                            "title": current["title"],
                            "blocks": [deepcopy(block)],
                            "layout": {**current.get("layout", {}), "sectionOrder": [block["id"]]},
                            "saveAsDraft": True,
                            "expectedUpdatedAt": current["updatedAt"],
                        }

                    measure(f"save-collection-{count}", "PUT", path, state.a.headers, save_body, samples=3)
                    document = state.a.request("GET", path)
                    measure(f"publish-collection-{count}", "POST", path + "/publish", state.a.headers, samples=3)
                    public = exchange(state.app, "GET", public_path)[2]
                    print(
                        json.dumps(
                            {
                                "case": "persisted-document-size-synthetic-collection",
                                "count": count,
                                "json_bytes": len(json.dumps(document).encode()),
                                "bson_bytes": len(BSON.encode(document)),
                                "public_json_bytes": len(json.dumps(public).encode()),
                            }
                        ),
                        flush=True,
                    )
                for mode in ["RGB", "RGBA"]:
                    content = image((2400, 1600), mode)
                    elapsed = []
                    for _ in range(3):
                        started = perf_counter()
                        _, _, variants = image_variants(content, "image/png")
                        elapsed.append((perf_counter() - started) * 1000)
                    print(
                        json.dumps(
                            {
                                "case": "media-processing-synthetic",
                                "mode": mode,
                                "samples": 3,
                                "median_ms": median(elapsed),
                                "original_bytes": len(content),
                                "variants": {
                                    name: {
                                        "bytes": len(value["content"]),
                                        "width": value["width"],
                                        "height": value["height"],
                                    }
                                    for name, value in variants.items()
                                },
                            }
                        ),
                        flush=True,
                    )
    finally:
        os.chdir(previous)
        socket.socket.connect = original_connect
        logging.disable(logging.NOTSET)


if __name__ == "__main__":
    main()

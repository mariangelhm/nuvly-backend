"""Offline CPU/serialization comparison. Read actual template fixtures from stdin; never MongoDB."""

import json
import logging
import sys
from copy import deepcopy
from pathlib import Path
from statistics import median
from time import perf_counter
from types import SimpleNamespace
from zlib import compress

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    from app.modules.domain.catalog_cards import compact_catalog_card
    from app.modules.domain.configs import WEBSITE_TEMPLATE_CONFIG
    from app.modules.domain.template_service import TemplateService

    sys.stdin.reconfigure(encoding="utf-8")
    documents = json.load(sys.stdin)
    logging.disable(logging.CRITICAL)
    repository = SimpleNamespace(
        database_name=lambda: "offline-fixture",
        find_documents=lambda *args, **kwargs: deepcopy(documents),
        find_public_card_documents=lambda *args, **kwargs: [compact_catalog_card(doc) for doc in documents],
    )
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository)
    for compact in (False, True):
        samples = []
        for _ in range(30):
            started = perf_counter()
            result = service.list_public(limit=len(documents), compact=compact, base_url="https://local.test")
            encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
            samples.append((perf_counter() - started) * 1000)
        print(
            json.dumps(
                {
                    "mode": "offline-catalog-projection-serialization-no-database-or-network",
                    "compact": compact,
                    "configurations": len(documents),
                    "samples": len(samples),
                    "medianMs": median(samples),
                    "p95Ms": sorted(samples)[28],
                    "jsonBytes": len(encoded),
                    "deflateBytes": len(compress(encoded)),
                    "note": "Full vs compact service/JSON CPU only; not MongoDB or HTTP latency.",
                }
            )
        )


if __name__ == "__main__":
    main()

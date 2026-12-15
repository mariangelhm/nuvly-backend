"""Exercise publication and BSON recovery using only new synthetic databases."""

import argparse
import hashlib
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

from bson import BSON, decode_all
from pymongo.errors import AutoReconnect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def reserve_databases(settings, client, source, target):
    from app.operations.staging_validation import validate_isolated_target

    for name in (source, target):
        validate_isolated_target(settings, name)
    if source == target:
        raise ValueError("DISTINCT_DATABASES_REQUIRED")
    existing = set(client.list_database_names())
    if existing.intersection((source, target)):
        raise ValueError("VALIDATION_DATABASE_ALREADY_EXISTS")
    for name in (source, target):
        client[name].create_collection("validation_control")


def exercise(settings, client, source, target, artifact_directory, checks=None):
    from app.core.errors import NuvlyError
    from app.modules.domain.schemas import (
        CustomerData,
        CustomerProjectCreate,
        CustomerWebsiteUpdate,
        WebsiteTemplateCreate,
    )
    from app.modules.domain.services import (
        CUSTOMER_WEBSITE_CONFIG,
        WEBSITE_TEMPLATE_CONFIG,
        CustomerProjectService,
        TemplateService,
    )
    from app.modules.domain.website_versions import WebsiteVersionsService
    from app.modules.pricing.service import ensure_pricing_seed
    from app.operations.staging_validation import ValidationRepository
    from scripts.migrate_security_indexes import migrate

    reserve_databases(settings, client, source, target)
    db = client[source]
    checks = {} if checks is None else checks

    def check(name, condition, **details):
        checks[name] = {"status": "passed" if condition else "failed", **details}
        if not condition:
            raise AssertionError(name)

    class Repository(ValidationRepository):
        lose_reply = False

        def database_name(self):
            return self.database.name

        def replace_document(self, collection_name, *args, **kwargs):
            result = super().replace_document(collection_name, *args, **kwargs)
            if self.lose_reply and collection_name == "customer_websites":
                self.lose_reply = False
                raise AutoReconnect("Injected lost acknowledgement after committed synthetic write")
            return result

    repo = Repository(db)
    for name in ("website_templates", "website_template_snapshots", "customer_websites", "customer_website_snapshots"):
        db[name].create_index("id", unique=True)
        if name.endswith("snapshots"):
            db[name].create_index([("sourceId", 1), ("version", 1)], unique=True)
    # Exercise replacement of legacy definitions and repeatability only in fixtures.
    db.customer_websites.create_index("slug", unique=True)
    migrate(db)
    check("indexMigrationRepeatable", migrate(db) == [])
    ensure_pricing_seed(repository=repo)
    templates = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repo)
    template = templates.create(
        WebsiteTemplateCreate.model_validate(
            {
                "title": "Synthetic recovery canary",
                "slug": "synthetic-recovery-canary",
                "experienceType": "web",
                "styles": {"themeId": "sunrise"},
                "layout": {"sectionOrder": ["blk_hero"]},
                "blocks": [
                    {
                        "id": "blk_hero",
                        "type": "hero",
                        "variant": "H1",
                        "enabled": True,
                        "order": 1,
                        "props": {},
                        "settings": {},
                    }
                ],
                "seo": {"title": "Canary", "description": "Synthetic", "noIndex": True},
                # Synthetic canary in newly reserved validation databases only.
                "metadata": {
                    "catalogVisible": True,
                    "approvalStatus": "visual_approved",
                    "category": "landing",
                    "coverImage": "/assets/cover.jpg",
                    "tags": [],
                    "basePrice": 149,
                },
                "websiteData": {"industry": "creative-services", "businessName": "Synthetic canary"},
            }
        )
    )
    templates.publish(template["id"])
    projects = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=repo)
    project = projects.create_from_template(
        CustomerProjectCreate(
            templateId=template["id"],
            customerData=CustomerData(name="Synthetic", email="canary@example.test", phone="123"),
        )
    )
    db.customer_websites.update_one(
        {"id": project["id"]},
        {
            "$set": {
                "ownerId": "synthetic-owner",
                "ownerEmail": "canary@example.test",
                "publicSlug": "synthetic-recovery",
                "payment": {"status": "paid", "testMode": True, "environment": "integration", "paymentId": "synthetic"},
            }
        },
    )
    original = projects.publish(project["id"])
    before = projects.get(project["id"])
    saved = projects.update_for_owner(
        project["id"],
        CustomerWebsiteUpdate(
            title="Edited synthetic canary", saveAsDraft=False, expectedUpdatedAt=before["updatedAt"]
        ),
        owner_id="synthetic-owner",
    )
    public = projects.get_published_by_slug("synthetic-recovery")
    check(
        "publishedEditorRoundtrip",
        public["snapshot"]["title"] == saved["title"]
        and public["id"] == saved["publishedSnapshotId"]
        and public["version"] == 2,
    )
    for operation, name, expected_code in (
        (
            lambda: projects.get_for_owner(project["id"], owner_id="other-owner"),
            "ownerIsolation",
            "CUSTOMER_PROJECT_FORBIDDEN",
        ),
        (
            lambda: projects.update_for_owner(
                project["id"],
                CustomerWebsiteUpdate(title="Stale", expectedUpdatedAt=before["updatedAt"]),
                owner_id="synthetic-owner",
            ),
            "staleWriteRejected",
            "PROJECT_VERSION_CONFLICT",
        ),
    ):
        try:
            operation()
        except NuvlyError as error:
            check(name, error.code == expected_code)
        else:
            check(name, False)
    # A real Mongo write commits; only its acknowledgement is fault-injected.
    repo.lose_reply = True
    try:
        projects.update_for_owner(
            project["id"],
            CustomerWebsiteUpdate(
                title="Committed despite lost reply", saveAsDraft=False, expectedUpdatedAt=saved["updatedAt"]
            ),
            owner_id="synthetic-owner",
        )
    except AutoReconnect:
        pass
    else:
        check("faultInjectionTriggered", False)
    reconciled = projects.get(project["id"])
    public = projects.get_published_by_slug("synthetic-recovery")
    check(
        "lostAcknowledgementReconciliation",
        reconciled["title"] == "Committed despite lost reply"
        and public["snapshot"]["title"] == reconciled["title"]
        and public["id"] == reconciled["publishedSnapshotId"],
    )
    restored = WebsiteVersionsService(repo).restore(
        project["id"], original["id"], public["id"], {"id": "synthetic-admin", "name": "Synthetic"}
    )
    check(
        "versionRollback",
        projects.get(project["id"])["title"] == original["snapshot"]["title"]
        and projects.get_published_by_slug("synthetic-recovery")["id"] == restored["snapshotId"],
    )

    # Quiescent synthetic fixtures only: this is not a consistent live backup tool.
    artifact_directory.mkdir(parents=True, exist_ok=False)
    manifest = {}
    started = perf_counter()
    for name in sorted(db.list_collection_names()):
        data = b"".join(BSON.encode(row) for row in db[name].find({}).sort("_id", 1))
        (artifact_directory / (name + ".bson")).write_bytes(data)
        manifest[name] = {"sha256": hashlib.sha256(data).hexdigest(), "count": db[name].count_documents({})}
        rows = decode_all(data)
        if rows:
            client[target][name].insert_many(rows)
        for index in db[name].list_indexes():
            if index["name"] != "_id_":
                options = {
                    key: index[key]
                    for key in ("name", "unique", "partialFilterExpression", "expireAfterSeconds")
                    if key in index
                }
                client[target][name].create_index(list(index["key"].items()), **options)
    duration_ms = round((perf_counter() - started) * 1000)
    for name, entry in manifest.items():
        data = b"".join(BSON.encode(row) for row in client[target][name].find({}).sort("_id", 1))
        check(
            "restore_" + name,
            hashlib.sha256(data).hexdigest() == entry["sha256"]
            and client[target][name].index_information() == db[name].index_information(),
            documents=entry["count"],
        )
    (artifact_directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    recovered = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=Repository(client[target]))
    check(
        "restoredPublicRead",
        recovered.get_published_by_slug("synthetic-recovery") == projects.get_published_by_slug("synthetic-recovery"),
    )
    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "mode": "synthetic-recovery",
        "source": source,
        "target": target,
        "fixturesRetained": True,
        "checks": checks,
        "fixtureExportAndRestoreMs": duration_ms,
        "phaseComplete": False,
        "limits": [
            "No live backup or hosting restart",
            "Lost acknowledgement injected after a real write; no network partition",
            "Payment entitlement is synthetic; no bank transaction",
            "No browser or final-domain cookie validation",
        ],
    }


def main():
    from app.core.config import Settings
    from app.operations.staging_validation import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    client = None
    checks = {}
    try:
        if args.artifacts.exists():
            raise ValueError("NEW_ARTIFACT_DIRECTORY_REQUIRED")
        settings = Settings(_env_file=ROOT / ".env")
        client = connect(settings)
        report = exercise(settings, client, args.source, args.target, args.artifacts, checks)
    except Exception as error:
        report = {"phaseComplete": False, "checks": checks, "errorType": type(error).__name__}
    finally:
        if client is not None:
            client.close()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
    return (
        0
        if report.get("checks")
        and not report.get("errorType")
        and all(c["status"] == "passed" for c in report["checks"].values())
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())

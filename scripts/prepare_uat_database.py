"""Provision a NEW isolated UAT database; never modify an existing database."""

import argparse
import hashlib
import json
from copy import deepcopy
from pathlib import Path

from bson import json_util


def validate_destination(destination, configured, existing):
    if destination != "nuvly_uat" or destination == configured:
        raise ValueError("UAT_DESTINATION_REQUIRED")
    if destination in existing:
        raise ValueError("EXISTING_DATABASE_REFUSED")


def digest(documents):
    normalized = sorted(documents, key=lambda item: str(item.get("id", item.get("_id", ""))))
    return hashlib.sha256(json_util.dumps(normalized, sort_keys=True).encode()).hexdigest()


def complete_catalog(catalog):
    from app.core.utils import utc_now_iso
    from app.modules.pricing.seed import COMPONENT_SEEDS, TEMPLATE_CATEGORY_SEEDS

    result = deepcopy(catalog)
    for collection, seeds, key in (
        ("pricing_components", COMPONENT_SEEDS, "componentCode"),
        ("template_categories", TEMPLATE_CATEGORY_SEEDS, "categoryCode"),
    ):
        for seed in seeds:
            current = next(
                (
                    item
                    for item in result[collection]
                    if (item.get("productType"), item.get(key)) == (seed["productType"], seed[key])
                ),
                None,
            )
            if current is None:
                addition = deepcopy(seed)
                addition.setdefault("createdAt", utc_now_iso())
                addition.setdefault("updatedAt", addition["createdAt"])
                result[collection].append(addition)
            elif collection == "pricing_components":
                known = {item["variantCode"] for item in current.get("variants", [])}
                current.setdefault("variants", []).extend(
                    deepcopy(item) for item in seed.get("variants", []) if item["variantCode"] not in known
                )
    # Retain the historical pricing code and add the editor's current counterpart.
    legacy = next(
        (
            item
            for item in result["pricing_components"]
            if item.get("productType") == "website" and item.get("componentCode") == "whatsapp_floating"
        ),
        None,
    )
    if legacy and not any(
        item.get("productType") == "website" and item.get("componentCode") == "whatsappFloating"
        for item in result["pricing_components"]
    ):
        counterpart = deepcopy(legacy)
        counterpart.update(id="comp_uat_whatsapp_floating", componentCode="whatsappFloating")
        result["pricing_components"].append(counterpart)
    return result


def validate_templates(documents):
    from app.modules.domain.schemas import WebsiteTemplateCreate

    if len(documents) != 61:
        raise ValueError("EXPECTED_61_BASIC_TEMPLATES")
    ids = [item.get("metadata", {}).get("localPresetId") for item in documents]
    if not all(ids) or len(set(ids)) != 61:
        raise ValueError("PRESET_IDENTITIES_REQUIRED")
    for item in documents:
        if item.get("planTier") != "plus" or len(item["metadata"].get("suggestedThemeIds", [])) != 3:
            raise ValueError("BASIC_PLAN_AND_THREE_PALETTES_REQUIRED")
    return [WebsiteTemplateCreate.model_validate(item) for item in documents]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="nuvly_uat")
    parser.add_argument("--templates", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)

    from app.core.config import get_settings
    from app.core.database import close_database, create_indexes, get_client
    from app.core.utils import utc_now_iso
    from app.modules.domain.services import WEBSITE_TEMPLATE_CONFIG, TemplateService
    from scripts.migrate_security_indexes import migrate

    settings = get_settings()
    reference_name = settings.mongodb_db_name
    documents = json.loads(args.templates.read_text(encoding="utf-8"))
    payloads = validate_templates(documents)
    try:
        client = get_client()
        existing = client.list_database_names()
        if args.resume:
            validate_destination(args.database, reference_name, [])
        else:
            validate_destination(args.database, reference_name, existing)
        reference = client[reference_name]
        catalog = {
            name: list(reference[name].find({}, {"_id": 0}))
            for name in ("pricing_plans", "pricing_components", "template_categories")
        }
        if not all(catalog.values()):
            raise ValueError("REFERENCE_CATALOG_REQUIRED")
        before = {name: digest(items) for name, items in catalog.items()}
        completed = complete_catalog(catalog)
        plan = {
            "database": args.database,
            "reference": reference_name,
            "templates": len(payloads),
            "referenceCounts": {name: len(items) for name, items in catalog.items()},
            "apply": args.apply,
        }
        print(json.dumps(plan), flush=True)
        if not args.apply:
            return 0

        target = client[args.database]
        if args.resume:
            marker = target.uat_setup.find_one({"_id": "initial"})
            if not marker or marker.get("status") != "preparing" or marker.get("referenceDigests") != before:
                raise ValueError("OWNED_INCOMPLETE_SETUP_REQUIRED")
            for name in ("users", "payments", "customer_websites", "customer_invitations", "auth_sessions"):
                if target[name].count_documents({}):
                    raise ValueError("BUSINESS_DATA_PRESENT")
        else:
            # create_collection fails if another operator reserved this destination.
            target.create_collection("uat_setup")
            target.uat_setup.insert_one(
                {
                    "_id": "initial",
                    "createdAt": utc_now_iso(),
                    "status": "preparing",
                    "referenceDatabase": reference_name,
                    "referenceDigests": before,
                }
            )
        settings.mongodb_db_name = args.database
        migrate(target)
        create_indexes()
        for name, items in completed.items():
            for item in items:
                target[name].replace_one({"id": item["id"]}, item, upsert=True)
        service = TemplateService(WEBSITE_TEMPLATE_CONFIG)
        for position, (source, payload) in enumerate(zip(documents, payloads, strict=True), start=1):
            previous = target.website_templates.find_one(
                {"metadata.localPresetId": source["metadata"]["localPresetId"]}
            )
            created = previous or service.create(payload)
            if created["templateStatus"] != "draft" or created.get("publishedSnapshotId"):
                raise ValueError("DRAFT_ONLY_REQUIRED")
            if created["metadata"].get("approvalStatus") != source["metadata"].get("approvalStatus"):
                raise ValueError("REVIEW_STATE_CHANGED")
            if position % 10 == 0:
                print(json.dumps({"importedDrafts": position, "total": len(payloads)}), flush=True)
        if target.website_templates.count_documents({}) != 61:
            raise ValueError("TEMPLATE_COUNT_MISMATCH")
        for name, expected in before.items():
            if digest(list(reference[name].find({}, {"_id": 0}))) != expected:
                raise ValueError("REFERENCE_CHANGED_DURING_SETUP")
            if digest(list(target[name].find({}, {"_id": 0}))) != digest(completed[name]):
                raise ValueError("CATALOG_COPY_MISMATCH")
        target.uat_setup.update_one(
            {"_id": "initial"}, {"$set": {"status": "catalog_ready", "updatedAt": utc_now_iso()}}
        )
        print(
            json.dumps(
                {
                    "database": args.database,
                    "status": "catalog_ready",
                    "templates": 61,
                    "publishedTemplates": 0,
                    "copiedCustomers": 0,
                    "copiedPayments": 0,
                }
            ),
            flush=True,
        )
        return 0
    finally:
        settings.mongodb_db_name = reference_name
        close_database()


if __name__ == "__main__":
    raise SystemExit(main())

"""Public collection projection; never mutates private drafts or stored history."""

from copy import deepcopy
from typing import Any

from app.modules.domain.component_contracts import CONTRACTS


def project_collection_block(value: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(value)
    props = result.get("props")
    if not isinstance(props, dict) or not isinstance(props.get("collections"), dict):
        return result
    declarations = CONTRACTS.get("collectionContracts", {}).get(result.get("type"), {})
    for key, collection in props["collections"].items():
        if key not in declarations or not isinstance(collection, dict):
            continue
        # Presence is authoritative. A backup must never become public content.
        props.pop(key, None)
        collection.pop("legacy", None)
        items = collection.get("items")
        categories = collection.get("categories")
        if not isinstance(items, list) or not isinstance(categories, list):
            continue
        enabled_categories = {
            category.get("id")
            for category in categories
            if isinstance(category, dict)
            and isinstance(category.get("id"), str)
            and category.get("enabled") is not False
        }
        collection["items"] = [
            item
            for item in items
            if isinstance(item, dict)
            and item.get("enabled") is not False
            and (
                item.get("categoryId") is None
                or isinstance(item.get("categoryId"), str)
                and item["categoryId"] in enabled_categories
            )
        ]
        used_categories = {
            item.get("categoryId") for item in collection["items"] if isinstance(item.get("categoryId"), str)
        }
        collection["categories"] = [
            category
            for category in categories
            if isinstance(category, dict) and isinstance(category.get("id"), str) and category["id"] in used_categories
        ]
        if key == "itemsText":
            descriptors = CONTRACTS.get("collectionItemProperties", {}).get(result.get("type"), {})
            for item in collection["items"]:
                for field, descriptor in descriptors.items():
                    if descriptor.get("type") == "array" and isinstance(item.get(field), list):
                        item[field] = [
                            row for row in item[field] if isinstance(row, dict) and row.get("enabled") is not False
                        ]
        if key == "itemsText":
            prefix = CONTRACTS.get("collectionImagePrefixes", {}).get(result.get("type"))
            for field in list(props):
                if prefix and field.startswith(prefix) and field[len(prefix) :].isdigit():
                    del props[field]
                elif result.get("type") == "socialProof" and field.startswith(("proofVideoUrl", "proofVideoFile")):
                    del props[field]
            if isinstance(props.get("destinations"), dict):
                props["destinations"] = {
                    slot: action for slot, action in props["destinations"].items() if not slot.startswith("item:")
                }
        styles = (result.get("settings") or {}).get("fieldStyles")
        if isinstance(styles, dict):
            for field in list(styles):
                if field.startswith(key + "::"):
                    del styles[field]
    return result


def public_collection_tree(value: Any) -> Any:
    if isinstance(value, list):
        return [public_collection_tree(item) for item in value]
    if not isinstance(value, dict):
        return value
    current = project_collection_block(value) if isinstance(value.get("props"), dict) else value
    return {key: public_collection_tree(item) for key, item in current.items()}

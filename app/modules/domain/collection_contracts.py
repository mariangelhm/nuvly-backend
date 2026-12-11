"""Structured collection writes. Reading old snapshots never transforms data."""

import re
from typing import Any

from app.modules.domain.commercial_content import validate_commercial_block, validate_structured_value
from app.modules.domain.destinations import safe_legacy_href, safe_media_url, validate_destination


def validate_block_collections(
    block: dict[str, Any], schema: dict[str, Any], blocks: list[Any] | None = None, pages: list[Any] | None = None
) -> None:
    props = block.get("props") or {}
    if "collections" not in props:
        validate_commercial_block(block)
        return
    collections = props["collections"]
    if not isinstance(collections, dict):
        raise ValueError("collections: utiliza un objeto.")
    declarations = schema.get("collectionContracts", {}).get(block.get("type"), {})
    for key, collection in collections.items():
        if key not in declarations or props.get("displayMode") == "config-hub":
            raise ValueError("Colección no admitida.")
        if (
            not isinstance(collection, dict)
            or collection.get("version") != schema["collectionVersion"]
            or isinstance(collection.get("version"), bool)
            or not isinstance(collection.get("items"), list)
            or not isinstance(collection.get("categories"), list)
        ):
            raise ValueError("Estructura o versión de colección inválida.")
        items, categories = collection["items"], collection["categories"]
        if max(len(items), len(categories)) > schema["collectionLimit"]:
            raise ValueError("Demasiados elementos.")
        identities: set[str] = set()
        for item in categories + items:
            if not isinstance(item, dict):
                raise ValueError("Elemento inválido.")
            identity = item.get("id")
            if not isinstance(identity, str) or not identity or len(identity) > 256 or identity in identities:
                raise ValueError("Identificador ausente o duplicado.")
            identities.add(identity)
            order = item.get("order")
            if isinstance(order, bool) or not isinstance(order, int) or order < 0:
                raise ValueError("Orden inválido.")
            if not isinstance(item.get("enabled"), bool):
                raise ValueError("Estado inválido.")
            for field in declarations[key]:
                if item.get(field) is not None and not isinstance(item[field], str):
                    raise ValueError(f"{field}: utiliza texto.")
            if key == "itemsText":
                for field, definition in schema.get("collectionItemProperties", {}).get(block.get("type"), {}).items():
                    validate_structured_value(item.get(field), definition, field)
            if item.get("extraValues") is not None and (
                not isinstance(item["extraValues"], list)
                or any(not isinstance(value, str) for value in item["extraValues"])
            ):
                raise ValueError("Campos adicionales inválidos.")
            if item.get("media") is not None:
                media = item["media"]
                if (
                    not isinstance(media, dict)
                    or media.get("url") not in (None, "")
                    and not safe_media_url(media["url"])
                ):
                    raise ValueError("Imagen inválida.")
            for field in ("explicitEmptyFields",):
                if item.get(field) is not None and (
                    not isinstance(item[field], list) or any(not isinstance(value, str) for value in item[field])
                ):
                    raise ValueError("Nombres de campos inválidos.")
            if item.get("fieldStyles") is not None and not isinstance(item["fieldStyles"], dict):
                raise ValueError("Estilos inválidos.")
            for field in ("legacyLine", "legacyDisplayIndex"):
                if item.get(field) is not None and (
                    isinstance(item[field], bool) or not isinstance(item[field], int) or item[field] < 0
                ):
                    raise ValueError("Índice de origen inválido.")
            if (
                isinstance(item.get("media"), dict)
                and item["media"].get("enabled") is not None
                and not isinstance(item["media"]["enabled"], bool)
            ):
                raise ValueError("Estado de imagen inválido.")
            if "action" in item:
                validate_destination(item["action"], blocks, pages)
            if item.get("rating") is not None and (type(item["rating"]) is not int or not 0 <= item["rating"] <= 5):
                raise ValueError("La valoración debe ser un entero entre 0 y 5, o estar vacía.")
            if key == "itemsText" and block.get("type") == "navigation":
                target = item.get("target") or ""
                if re.search(r"[:/%\\\x00-\x1f]", target) and not safe_legacy_href(target):
                    raise ValueError("Destino de navegación inválido.")
        category_ids = {category["id"] for category in categories}
        for item in items:
            category_id = item.get("categoryId")
            if category_id is not None and (
                not isinstance(category_id, str) or not category_id or category_id not in category_ids
            ):
                raise ValueError("Categoría inexistente.")

    validate_commercial_block(block)


def compact_collection_origins(block: dict[str, Any]) -> None:
    props = block.get("props") or {}
    collections = props.get("collections")
    if not isinstance(collections, dict):
        return
    for key, collection in collections.items():
        if not isinstance(collection, dict) or collection.get("version") != 1:
            continue
        legacy = collection.get("legacy")
        if isinstance(legacy, dict) and isinstance(legacy.get("raw"), str) and legacy["raw"] == props.get(key):
            del legacy["raw"]
            legacy["originField"] = key

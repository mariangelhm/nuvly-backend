"""Versioned web component writes; historic/opaque fields remain readable."""

import json
import re
from pathlib import Path
from typing import Any

from app.core.errors import NuvlyError
from app.modules.domain.collection_contracts import validate_block_collections
from app.modules.domain.demo_content import validate_demo_content
from app.modules.domain.destinations import destination_context

CONTRACTS = json.loads(Path(__file__).with_name("web_component_schema.json").read_text(encoding="utf-8"))
RESERVED_KEYS = {"__proto__", "prototype", "constructor"}


def validate_component_instance(block: dict[str, Any]) -> None:
    if block.get("contractVersion") not in (None, CONTRACTS["version"]) or isinstance(
        block.get("contractVersion"), bool
    ):
        raise ValueError("Versión de contrato no admitida.")
    definition = CONTRACTS["components"].get(block.get("type"))
    variant = block.get("variantCode") or block.get("variant")
    if not definition or variant not in definition["variants"]:
        if block.get("contractVersion") == CONTRACTS["version"]:
            raise ValueError("Componente o variante desconocidos.")
        if not definition:
            return  # Historical/operational extensions are opaque, never discarded.
    props = block.get("props") or {}
    if not isinstance(props, dict):
        raise ValueError("props: utiliza un objeto de propiedades.")
    properties = {**definition["properties"], **definition.get("variantProperties", {}).get(variant, {})}
    for key, field in properties.items():
        value = props.get(key)
        if value is None:
            if field["required"]:
                raise ValueError(f"{key}: campo obligatorio.")
            continue
        expected = field["type"]
        valid = {
            "string": isinstance(value, str),
            "boolean": isinstance(value, bool),
            "number": isinstance(value, (int, float)) and not isinstance(value, bool),
            "array": isinstance(value, list),
            "object": isinstance(value, dict),
            "null": value is None,
        }.get(expected, False)
        if not valid:
            raise ValueError(f"{key}: debe ser {expected}.")
        if field["required"] and value == "":
            raise ValueError(f"{key}: campo obligatorio.")

    def inspect(value: Any) -> None:
        if isinstance(value, list):
            for item in value:
                inspect(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                if key in RESERVED_KEYS:
                    raise ValueError(f"{key}: propiedad reservada.")
                inspect(item)

    inspect(props)
    validate_block_collections(block, CONTRACTS)
    validate_demo_content(block)
    from app.modules.domain.business_profiles import validate_business_bindings

    validate_business_bindings(block)
    settings = block.get("settings") or {}
    if not isinstance(settings, dict):
        raise ValueError("settings: utiliza un objeto de configuración.")
    for key, field in CONTRACTS.get("settings", {}).items():
        value = settings.get(key)
        if value is None:
            continue
        valid = {
            "string": isinstance(value, str),
            "object": isinstance(value, dict),
            "array": isinstance(value, list),
        }.get(field["type"], False)
        if not valid:
            raise ValueError(f"settings.{key}: debe ser {field['type']}.")
    for state in ("clearedMediaFields", "explicitEmptyFields", "disabledValueFields"):
        if isinstance(settings.get(state), list) and any(not isinstance(key, str) for key in settings[state]):
            raise ValueError(f"settings.{state}: utiliza nombres de campos.")
    if props.get("extensions") is not None and not isinstance(props["extensions"], dict):
        raise ValueError("extensions: utiliza un objeto de extensiones.")
    if block.get("contractVersion") == 1 and any(
        not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]*(?:\.[a-zA-Z][a-zA-Z0-9_-]*)+", key)
        for key in (props.get("extensions") or {})
    ):
        raise ValueError("extensions: utiliza nombres con espacio de nombres, por ejemplo marca.extra.")


def validate_website_components(document: dict[str, Any]) -> None:
    pages = document.get("pages") or (document.get("metadata") or {}).get("linkedPages") or []
    blocks = list(document.get("blocks") or []) + [block for page in pages for block in page.get("blocks", [])]
    reference_blocks, reference_pages = destination_context(document)
    for block in blocks:
        validate_component_instance(block)
        validate_block_collections(block, CONTRACTS, reference_blocks, reference_pages)


def assert_website_components(document: dict[str, Any]) -> None:
    try:
        validate_website_components(document)
        from app.modules.domain.commercial_content import validate_public_documents

        validate_public_documents(document)
    except ValueError as error:
        raise NuvlyError(str(error), 422, "INVALID_COMPONENT_CONTRACT") from error

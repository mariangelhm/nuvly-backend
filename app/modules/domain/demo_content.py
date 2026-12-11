"""Explicit demo provenance. Historic unmarked content is never inferred or migrated."""

from copy import deepcopy
from urllib.parse import quote, unquote

from app.core.errors import NuvlyError


def _collections(block):
    value = (block.get("props") or {}).get("collections")
    return (
        {key: collection for key, collection in value.items() if isinstance(collection, dict)}
        if isinstance(value, dict)
        else {}
    )


def _rows(collection):
    value = collection.get("items")
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def markers(block):
    metadata = (block.get("settings") or {}).get("demoContent")
    fields = metadata.get("fields") if isinstance(metadata, dict) else None
    result = dict(fields) if isinstance(fields, dict) else {}
    for name, collection in _collections(block).items():
        for row in _rows(collection):
            if not isinstance(row.get("demoContent"), dict) or not isinstance(row.get("id"), str):
                continue
            for field, state in row["demoContent"].items():
                key = ":".join(quote(str(part), safe="~()*!.'-") for part in (name, row["id"], field))
                result["row:" + key] = state
    return result


def validate_demo_content(block):
    value = (block.get("settings") or {}).get("demoContent")
    maps = []
    if value is not None:
        if (
            not isinstance(value, dict)
            or type(value.get("version")) is not int
            or value["version"] != 1
            or not isinstance(value.get("fields"), dict)
        ):
            raise ValueError("La procedencia del contenido es inválida.")
        maps.append(value["fields"])
    for collection in _collections(block).values():
        for row in _rows(collection):
            if "demoContent" in row:
                maps.append(row["demoContent"])
    for fields in maps:
        if not isinstance(fields, dict) or any(
            len(key) > 1024 or state not in ("demo", "confirmed") for key, state in fields.items()
        ):
            raise ValueError("La clasificación de demostración es inválida.")


def _value(block, key):
    parts = [unquote(part) for part in key.split(":")]
    props = block.get("props") or {}
    if len(parts) == 2 and parts[0] == "field":
        return props.get(parts[1])
    if len(parts) == 2 and parts[0] == "destination":
        return (props.get("destinations") or {}).get(parts[1])
    if len(parts) == 4 and parts[0] == "row":
        return next(
            (row.get(parts[3]) for row in _rows(_collections(block).get(parts[1], {})) if row.get("id") == parts[2]),
            None,
        )
    return None


def _hidden(block, field):
    settings = block.get("settings") or {}
    return (
        block.get("enabled") is False
        or (settings.get("elementVisibility") or {}).get(field) is False
        or field in (settings.get("disabledValueFields") or [])
        or ((settings.get("businessBindings") or {}).get(field) or {}).get("mode") in ("inherit", "hidden")
    )


def pending_fields(block):
    if (
        block.get("type") in ("mantenedor", "dashboard", "evaluations")
        or (block.get("props") or {}).get("displayMode") == "config-hub"
    ):
        return []
    pending = []
    for key, state in markers(block).items():
        if state != "demo":
            continue
        parts = [unquote(part) for part in key.split(":")]
        field = parts[1] if len(parts) > 1 else ""
        if parts[0] == "destination":
            field = {
                "primary": "buttonUrl",
                "secondary": "secondaryButtonUrl",
                "instagram": "instagramUrl",
                "tiktok": "tiktokUrl",
            }.get(field, field)
        if _hidden(block, field):
            continue
        if len(parts) == 4 and parts[0] == "row":
            collection = _collections(block).get(parts[1], {})
            row = next((row for row in _rows(collection) if row.get("id") == parts[2]), {})
            if row.get("enabled") is False or any(
                category.get("id") == row.get("categoryId") and category.get("enabled") is False
                for category in collection.get("categories", [])
            ):
                continue
        if (
            field in ("instagramUrl", "tiktokUrl")
            and (block.get("props") or {}).get(field.replace("Url", "Enabled")) is False
        ):
            continue
        value = _value(block, key)
        if value is not None and value != "" and value != []:
            pending.append(key)
    return pending


def _blocks(document, *, mirrors=False):
    pages = document.get("pages") or [{"id": "main", "blocks": document.get("blocks") or []}]
    ids = {page.get("id") for page in pages}
    extra = [
        page for page in (document.get("metadata") or {}).get("linkedPages", []) if mirrors or page.get("id") not in ids
    ]
    for page in [*pages, *extra]:
        for block in page.get("blocks") or []:
            yield page.get("id"), block
    if mirrors and document.get("pages"):
        primary = next((page for page in pages if page.get("kind") == "primary"), pages[0])
        for block in document.get("blocks") or []:
            yield primary.get("id"), block


def reconcile_demo_document(current, document):
    """Keep provenance on unchanged customer values even when metadata is stripped."""
    previous = {(page, block.get("id")): block for page, block in _blocks(current)}
    for page, block in _blocks(document, mirrors=True):
        old = previous.get((page, block.get("id")))
        if not old:
            continue
        fields = {**markers(old), **markers(block)}
        for key, state in markers(old).items():
            if state == "demo" and _value(old, key) != _value(block, key):
                fields.pop(key, None)
        if not fields and not markers(old):
            continue
        scalar = {}
        for collection in _collections(block).values():
            for row in _rows(collection):
                row.pop("demoContent", None)
        for key, state in fields.items():
            parts = [unquote(part) for part in key.split(":")]
            if len(parts) == 4 and parts[0] == "row":
                row = next(
                    (row for row in _rows(_collections(block).get(parts[1], {})) if row.get("id") == parts[2]),
                    None,
                )
                if row is not None:
                    row.setdefault("demoContent", {})[parts[3]] = state
            else:
                scalar[key] = state
        block.setdefault("settings", {})["demoContent"] = {"version": 1, "fields": scalar}
    return document


def assert_demo_reviewed(document):
    if (document.get("experienceType") or document.get("productType")) == "invitation":
        return
    if any(pending_fields(block) for _, block in _blocks(document)):
        raise NuvlyError(
            "Revisa los datos de demostración antes de publicar. Puedes modificarlos, quitarlos o confirmar que corresponden a tu negocio.",
            422,
            "DEMO_CONTENT_REVIEW_REQUIRED",
        )


def public_demo_tree(value):
    """Remove provenance only from block settings and collection rows, never authored content."""
    if isinstance(value, list):
        return [public_demo_tree(item) for item in value]
    if not isinstance(value, dict):
        return value
    is_block = (
        isinstance(value.get("props"), dict) and isinstance(value.get("type"), str) and isinstance(value.get("id"), str)
    )
    result = deepcopy(value) if is_block else value
    if is_block:
        if isinstance(result.get("settings"), dict):
            result["settings"].pop("demoContent", None)
        for collection in _collections(result).values():
            for row in collection.get("items", []) if isinstance(collection.get("items"), list) else []:
                if isinstance(row, dict):
                    row.pop("demoContent", None)
    return {key: public_demo_tree(item) for key, item in result.items()}

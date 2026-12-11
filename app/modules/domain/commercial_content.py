"""Informational website collections; never operational inventory or billing."""

import json
import math
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs, urlsplit

from app.modules.domain.destinations import normalize_phone, safe_external_url, safe_media_url, valid_email

TYPES = {"products", "pricingPackages", "faq", "team", "promotions", "certifications", "documents"}


def amount(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]{1,6})?", value):
        return None
    try:
        number = Decimal(value)
        return number if number.is_finite() and math.isfinite(float(number)) else None
    except InvalidOperation:
        return None


def validate_structured_value(value, definition, path):
    if value is None:
        return
    expected = definition["type"]
    if expected == "array":
        if not isinstance(value, list) or len(value) > 100:
            raise ValueError(f"{path}: utiliza hasta 100 elementos.")
        identities = set()
        for row in value:
            if (
                not isinstance(row, dict)
                or not isinstance(row.get("id"), str)
                or not row["id"]
                or len(row["id"]) > 256
                or row["id"] in identities
                or type(row.get("order")) is not int
                or row["order"] < 0
                or type(row.get("enabled")) is not bool
            ):
                raise ValueError(f"{path}: identidad, orden o estado inválido.")
            identities.add(row["id"])
            for key, field in definition["fields"].items():
                validate_structured_value(row.get(key), field, f"{path}.{key}")
        return
    if not {"string": isinstance(value, str), "boolean": type(value) is bool}.get(expected, False):
        raise ValueError(f"{path}: debe ser {expected}.")
    if "options" in definition and value != "" and value not in [item["value"] for item in definition["options"]]:
        raise ValueError(f"{path}: opción inválida.")
    if not definition.get("validate"):
        return
    if definition.get("input") == "email" and value and not valid_email(value):
        raise ValueError(f"{path}: correo inválido.")
    if definition.get("input") == "tel" and value and not normalize_phone(value):
        raise ValueError(f"{path}: teléfono internacional inválido.")
    if definition.get("input") == "date" and value:
        try:
            if date.fromisoformat(value).isoformat() != value:
                raise ValueError()
        except ValueError:
            raise ValueError(f"{path}: fecha inválida.") from None
    if definition.get("input") == "url" and value and not safe_external_url(value):
        raise ValueError(f"{path}: enlace inválido.")
    if definition.get("input") in ("image", "document") and value and not safe_media_url(value):
        raise ValueError(f"{path}: referencia multimedia inválida.")


def validate_commercial_block(block):
    kind = block.get("type")
    if kind not in TYPES:
        return
    props = block.get("props") or {}

    def check_text(value):
        if isinstance(value, str) and len(value) > 20000:
            raise ValueError("Contenido comercial: cada texto admite hasta 20000 caracteres.")
        if isinstance(value, list):
            for node in value:
                check_text(node)
        elif isinstance(value, dict):
            for node in value.values():
                check_text(node)

    check_text(props)
    if len(json.dumps(props, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > 262144:
        raise ValueError("Contenido comercial: el componente supera 256 KiB.")
    columns = props.get("columns")
    if columns is not None and (type(columns) is not int or not 1 <= columns <= 4):
        raise ValueError("Columnas: utiliza un valor entre 1 y 4.")
    for key in ("itemGap", "cardRadius"):
        value = props.get(key)
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 80):
            raise ValueError(f"{key}: utiliza un valor entre 0 y 80.")
    if props.get("currency") and not re.fullmatch(r"[A-Z]{3}", props["currency"]):
        raise ValueError("Moneda de sección: utiliza un código de tres letras.")
    collections = props.get("collections") or {}
    feature_ids = {row["id"] for row in collections.get("featuresText", {}).get("items", [])}
    for row in collections.get("itemsText", {}).get("items", []):
        if kind in ("products", "pricingPackages", "promotions"):
            for key in ("price", "oldPrice", "discountAmount"):
                if (
                    row.get(key) not in (None, "")
                    and not (key == "price" and row.get("priceMode") not in ("fixed", "from"))
                    and amount(row[key]) is None
                ):
                    raise ValueError(f"{key}: importe no negativo, sin separadores de miles.")
            if row.get("currency") and not re.fullmatch(r"[A-Z]{3}", row["currency"]):
                raise ValueError("Moneda: utiliza un código de tres letras.")
            price, previous = amount(row.get("price")), amount(row.get("oldPrice"))
            if price is not None and previous is not None and row.get("priceMode") != "text" and price > previous:
                raise ValueError("El precio rebajado supera el anterior.")
            percentage = amount(row.get("percentage"))
            if row.get("percentage") not in (None, "") and (percentage is None or percentage > 100):
                raise ValueError("Descuento: utiliza un porcentaje entre 0 y 100.")
            if (
                percentage is not None
                and price is not None
                and previous
                and abs(percentage - (1 - price / previous) * 100) > Decimal("0.01")
            ):
                raise ValueError("El porcentaje no coincide con los precios.")
        for start, end in (("startDate", "endDate"), ("issueDate", "expiryDate")):
            if row.get(start) and row.get(end) and row[end] < row[start]:
                raise ValueError("La fecha final es anterior a la inicial.")
        if row.get("documentUrl") and row.get("externalDocumentUrl"):
            raise ValueError("Elige una sola fuente de PDF: biblioteca o URL externa.")
        if row.get("documentUrl") and not re.search(
            r"/media/assets/asset_[a-f0-9]{32}/content(?:\?|$)", row["documentUrl"]
        ):
            raise ValueError("Selecciona un PDF autorizado de la biblioteca.")
        if (
            row.get("percentage") not in (None, "")
            and amount(row.get("price")) is not None
            and amount(row.get("oldPrice")) == 0
        ):
            raise ValueError("No se puede calcular un porcentaje con precio anterior cero.")
        if (
            amount(row.get("discountAmount")) is not None
            and amount(row.get("price")) is not None
            and amount(row.get("oldPrice")) is not None
        ):
            if abs(amount(row["discountAmount"]) - (amount(row["oldPrice"]) - amount(row["price"]))) > Decimal(
                "0.000001"
            ):
                raise ValueError("El importe del descuento no coincide con los precios.")
        if row.get("documentUrl"):
            variants = parse_qs(urlsplit(row["documentUrl"]).query).get("variant", ["display"])
            if variants != ["display"]:
                raise ValueError("El PDF público debe utilizar la versión de consulta.")
        assigned = set()
        for feature in row.get("features", []):
            if feature.get("featureId") not in feature_ids or feature["featureId"] in assigned:
                raise ValueError("Característica inexistente o repetida; reasigna antes de eliminar.")
            assigned.add(feature["featureId"])


def validate_public_documents(document):
    """Publishing a snapshot must be an explicit decision for each public PDF."""
    if isinstance(document, list):
        for node in document:
            validate_public_documents(node)
    elif isinstance(document, dict):
        if document.get("type") in ("certifications", "documents"):
            for row in (document.get("props") or {}).get("collections", {}).get("itemsText", {}).get("items", []):
                if (row.get("documentUrl") or row.get("externalDocumentUrl")) and row.get(
                    "publicAuthorized"
                ) is not True:
                    raise ValueError("Confirma la autorización de uso público de cada PDF antes de publicar.")
        for key, node in document.items():
            if key not in ("mediaResources", "settings"):
                validate_public_documents(node)

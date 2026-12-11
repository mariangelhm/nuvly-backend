"""Lossless, private recovery envelope for a rollback that retains the v1 reader.

This module never writes MongoDB. The operator must authorize the destination
and use its normal compare-and-swap restore procedure in deployed environments.
"""

import hashlib
import json
from copy import deepcopy
from typing import Any

from app.modules.domain.component_contracts import validate_website_components
from app.modules.domain.destinations import validate_website_destinations

READER_VERSION = 1
FORMAT = "nuvly.collection-recovery"


def _checksum(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def create_recovery_package(document: dict[str, Any], snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    payload = {"document": deepcopy(document), "snapshots": deepcopy(snapshots)}
    package = {
        "format": FORMAT,
        "version": 1,
        "minimumReaderVersion": READER_VERSION,
        "payload": payload,
        "sha256": _checksum(payload),
    }
    site_id = document.get("id")
    if not isinstance(site_id, str) or not site_id:
        raise ValueError("Identidad del sitio inválida.")
    open_recovery_package(package, expected_site_id=site_id, reader_version=READER_VERSION)
    return package


def open_recovery_package(package: dict[str, Any], *, expected_site_id: str, reader_version: int) -> dict[str, Any]:
    if package.get("format") != FORMAT or type(package.get("version")) is not int or package["version"] != 1:
        raise ValueError("Formato de recuperación no admitido.")
    required = package.get("minimumReaderVersion")
    if (
        type(required) is not int
        or required != READER_VERSION
        or type(reader_version) is not int
        or reader_version < required
    ):
        raise ValueError(
            "La reversión necesita conservar el lector de colecciones v1; el lector anterior es incompatible."
        )
    payload = package.get("payload")
    if not isinstance(payload, dict) or package.get("sha256") != _checksum(payload):
        raise ValueError("El paquete de recuperación está incompleto o fue modificado.")
    document, snapshots = payload.get("document"), payload.get("snapshots")
    if not isinstance(document, dict) or not isinstance(snapshots, list):
        raise ValueError("Estado de recuperación inválido.")
    if not isinstance(expected_site_id, str) or not expected_site_id or document.get("id") != expected_site_id:
        raise ValueError("El paquete no corresponde al sitio de destino.")
    validate_website_components(document)
    validate_website_destinations(document)
    identities = set()
    for snapshot in snapshots:
        if not isinstance(snapshot, dict) or snapshot.get("sourceId") != expected_site_id:
            raise ValueError("Snapshot de otro sitio.")
        identity = snapshot.get("id")
        if (
            not isinstance(identity, str)
            or not identity
            or identity in identities
            or not isinstance(snapshot.get("snapshot"), dict)
        ):
            raise ValueError("Identidad o contenido de snapshot inválidos.")
        identities.add(identity)
        # Old immutable snapshots stay byte-for-byte data-equivalent; new v1
        # collections must still satisfy the reader's structural contract.
        validate_website_components(snapshot["snapshot"])
    return deepcopy(payload)

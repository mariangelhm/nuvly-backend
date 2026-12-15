"""Write-time destination policy; readers keep historical documents unchanged."""

import re
import unicodedata
from ipaddress import ip_address
from urllib.parse import unquote, urlsplit

from app.core.errors import NuvlyError

DESTINATION_ERROR = (
    "Revisa el destino: utiliza un enlace válido, un teléfono internacional o una sección/página disponible."
)
LINK_FIELDS = {
    "buttonUrl",
    "secondaryButtonUrl",
    "loginUrl",
    "instagramUrl",
    "tiktokUrl",
    "facebookUrl",
    "youtubeUrl",
    "linkedinUrl",
    "pinterestUrl",
    "twitterUrl",
    "threadsUrl",
    "websiteUrl",
    "contactUrl",
    "mapUrl",
    "documentUrl",
    "downloadUrl",
    "href",
    "url",
}
MEDIA_FIELD = re.compile(r"^(?:videoUrl|heroVideo|storyVideo|proofVideo(?:Url|File)\d+|embedUrl)$")
DESTINATION_FIELDS = {
    "none": set(),
    "section": {"blockId"},
    "page": {"pageId"},
    "external": {"url"},
    "document": {"url"},
    "phone": {"number"},
    "email": {"address"},
    "whatsapp": {"number", "message"},
}
EMBED_HOSTS = {
    "www.youtube-nocookie.com",
    "www.youtube.com",
    "youtube.com",
    "youtu.be",
    "maps.google.com",
    "open.spotify.com",
    "embed.music.apple.com",
}


def has_controls(value: str) -> bool:
    return any(unicodedata.category(character) in {"Cc", "Cf"} for character in value)


def clean(value: object) -> str:
    return value.strip() if isinstance(value, str) and len(value) <= 4096 and not has_controls(value) else ""


def decoded(value: str) -> str:
    try:
        for index in range(4):
            if re.search(r"%(?![a-fA-F0-9]{2})", value):
                return value if index else ""
            next_value = unquote(value, errors="strict")
            if next_value == value:
                return value
            value = next_value
        return value
    except UnicodeError, ValueError:
        return ""


def safe_external_url(value: object) -> bool:
    raw = clean(value)
    inspection = decoded(raw)
    if not raw or not inspection or has_controls(inspection) or "\\" in inspection or any(c.isspace() for c in raw):
        return False
    try:
        url = urlsplit(raw)
        if url.scheme.lower() not in {"http", "https"} or not raw.lower().startswith(url.scheme.lower() + "://"):
            return False
        host = url.hostname
        if not host or url.username is not None or url.password is not None or "%" in host:
            return False
        ascii_host = host.encode("idna").decode("ascii")
        if ":" in ascii_host:
            ip_address(ascii_host)
        elif not all(
            re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
            for label in ascii_host.rstrip(".").split(".")
        ):
            return False
        port = url.port
        return port is None or 0 <= port <= 65535
    except ValueError, UnicodeError:
        return False


def normalize_phone(value: object) -> str:
    raw = clean(value)
    if not re.fullmatch(r"\+?[\d ().-]+", raw, re.ASCII):
        return ""
    number = re.sub(r"[ ().+-]", "", raw)
    return number if re.fullmatch(r"[1-9]\d{6,14}", number, re.ASCII) else ""


def valid_email(value: object) -> bool:
    raw = clean(value)
    if len(raw) > 254 or re.search(r'[\s<>"(),;:%?&#\\]', raw) or raw.count("@") != 1:
        return False
    local, host = raw.rsplit("@", 1)
    if (
        not re.fullmatch(r"[A-Za-z0-9.!#$'*+/=^_`{|}~-]{1,64}", local)
        or local.startswith(".")
        or local.endswith(".")
        or ".." in local
    ):
        return False
    return "." in host and all(
        re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label) for label in host.split(".")
    )


def safe_legacy_href(value: object) -> bool:
    raw = clean(value)
    if not raw:
        return False
    if raw.lower().startswith("tel:"):
        return bool(normalize_phone(raw[4:]))
    if raw.lower().startswith("mailto:"):
        return valid_email(raw[7:])
    if raw.startswith("#"):
        return bool(re.fullmatch(r"#[A-Za-z0-9_-]+", raw))
    if raw.startswith("/") and not raw.startswith("//"):
        inspection = decoded(raw)
        return bool(
            inspection
            and not inspection.startswith("//")
            and not has_controls(inspection)
            and "\\" not in inspection
            and not any(c.isspace() for c in raw)
        )
    return safe_external_url(raw)


def safe_media_url(value: object, *, embed: bool = False) -> bool:
    if embed:
        if not safe_external_url(value):
            return False
        url = urlsplit(clean(value))
        return bool(
            url.hostname in {"www.youtube-nocookie.com", "www.youtube.com", "youtube.com"}
            and url.path.startswith("/embed/")
            or url.hostname in {"www.google.com", "google.com", "maps.google.com"}
            and url.path.startswith("/maps")
            or url.hostname == "open.spotify.com"
            and url.path.startswith("/embed/")
            or url.hostname == "embed.music.apple.com"
        )
    raw = clean(value)
    return safe_external_url(raw) or (raw.startswith("/") and safe_legacy_href(raw))


def valid_youtube_url(value: object) -> bool:
    if not safe_external_url(value):
        return False
    from urllib.parse import parse_qs

    url = urlsplit(clean(value))
    if url.hostname not in {"youtube.com", "www.youtube.com", "m.youtube.com", "www.youtube-nocookie.com", "youtu.be"}:
        return False
    if url.hostname == "youtu.be":
        video_id = url.path[1:]
    elif url.path == "/watch":
        video_id = parse_qs(url.query).get("v", [""])[0]
    elif url.path.startswith(("/embed/", "/shorts/")):
        video_id = url.path.split("/")[2]
    else:
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id))


def validate_block_media(kind: str, variant: str, props: dict) -> None:
    if (
        (kind == "youtubeVideo" or variant == "HP2-Editorial-Video-Youtube")
        and props.get("videoUrl")
        and not valid_youtube_url(props["videoUrl"])
    ):
        raise ValueError("Ingresa un enlace válido de YouTube.")
    for key, value in props.items():
        if re.fullmatch(r"proofVideoUrl\d+", key) and value and not valid_youtube_url(value):
            raise ValueError("Ingresa un enlace válido de YouTube.")


def validate_destination(value: object, blocks: list | None = None, pages: list | None = None) -> None:
    if not isinstance(value, dict) or not isinstance(value.get("type"), str) or value["type"] not in DESTINATION_FIELDS:
        raise ValueError(DESTINATION_ERROR)
    kind = value["type"]
    if set(value) - {"type"} - DESTINATION_FIELDS[kind]:
        raise ValueError(DESTINATION_ERROR)
    valid = False
    if kind == "none":
        valid = True
    elif kind in {"external", "document"}:
        valid = safe_external_url(value.get("url"))
    elif kind in {"phone", "whatsapp"}:
        valid = bool(normalize_phone(value.get("number")))
        if kind == "whatsapp":
            message = value.get("message", "")
            valid = valid and isinstance(message, str) and len(message) <= 2000 and not has_controls(message)
    elif kind == "email":
        valid = valid_email(value.get("address"))
    elif kind == "section":
        valid = isinstance(value.get("blockId"), str) and bool(value["blockId"])
        if blocks is not None:
            valid = valid and any(
                block.get("id") == value["blockId"] and block.get("enabled") is not False for block in blocks
            )
    elif kind == "page":
        valid = isinstance(value.get("pageId"), str) and bool(value["pageId"])
        if pages is not None:
            valid = valid and any(
                page.get("id") == value["pageId"]
                and page.get("enabled") is not False
                and (page.get("settings") or {}).get("enabled") is not False
                for page in pages
            )
    if not valid:
        raise ValueError(DESTINATION_ERROR)


def validate_link_fields(value: object, blocks: list | None = None, pages: list | None = None) -> None:
    if isinstance(value, list):
        for item in value:
            validate_link_fields(item, blocks, pages)
    if not isinstance(value, dict):
        return
    for key, item in value.items():
        if key == "settings" and isinstance(item, dict):
            # Both current and retained variant visibility maps contain
            # booleans/null, not destinations. Keep validating URL-like data
            # anywhere else, including malformed values in these maps.
            settings = {}
            for name, flag in item.items():
                visibility_map = name in {"elementVisibility", "retainedVariantVisibility"}
                if (
                    visibility_map
                    and isinstance(flag, dict)
                    and all(value is None or isinstance(value, bool) for value in flag.values())
                ):
                    continue
                settings[name] = flag
            validate_link_fields(settings, blocks, pages)
            continue
        if key == "destinations":
            if not isinstance(item, dict):
                raise ValueError(DESTINATION_ERROR)
            for destination in item.values():
                validate_destination(destination, blocks, pages)
        elif key in LINK_FIELDS and item not in (None, ""):
            if not safe_legacy_href(item):
                raise ValueError(f"{key}: {DESTINATION_ERROR}")
        elif MEDIA_FIELD.fullmatch(key) and item not in (None, ""):
            if not safe_media_url(item, embed=key == "embedUrl"):
                raise ValueError(f"{key}: {DESTINATION_ERROR}")
        elif key == "phoneNumber" and item not in (None, "") and not normalize_phone(item):
            raise ValueError("Ingresa un teléfono con código internacional válido.")
        elif key == "contactEmail" and item not in (None, "") and not valid_email(item):
            raise ValueError("Ingresa un correo electrónico válido.")
        else:
            validate_link_fields(item, blocks, pages)


def destination_context(document: dict) -> tuple[list, list]:
    pages = document.get("pages") or (document.get("metadata") or {}).get("linkedPages") or []
    reference_blocks = list(document.get("blocks") or []) + [
        {**block, "enabled": False}
        if page.get("enabled") is False or (page.get("settings") or {}).get("enabled") is False
        else block
        for page in pages
        for block in page.get("blocks", [])
    ]
    return reference_blocks, pages


def validate_website_destinations(document: dict) -> None:
    pages = document.get("pages") or (document.get("metadata") or {}).get("linkedPages") or []
    blocks = list(document.get("blocks") or []) + [block for page in pages for block in page.get("blocks", [])]
    reference_blocks, _ = destination_context(document)
    for block in blocks:
        candidate = block
        collections = (block.get("props") or {}).get("collections")
        structured = isinstance(collections, dict) and "itemsText" in collections
        if structured:
            props = dict(block.get("props") or {})
            props["destinations"] = {
                key: value for key, value in props.get("destinations", {}).items() if not key.startswith("item:")
            }
            candidate = {**block, "props": props}
        validate_link_fields(candidate, reference_blocks, pages)
        validate_block_media(block.get("type", ""), block.get("variant", ""), block.get("props") or {})
        if block.get("type") == "navigation" and not structured:
            for row in str((block.get("props") or {}).get("itemsText") or "").splitlines():
                parts = row.split("|")
                target = parts[1].strip() if len(parts) > 1 else ""
                # Legacy labels remain compatible. Anything URL-like must parse safely.
                if target and re.search(r"[:/%\\\x00-\x1f]", target) and not safe_legacy_href(target):
                    raise ValueError(DESTINATION_ERROR)
    validate_link_fields(document.get("content") or {}, reference_blocks, pages)
    validate_link_fields([{**page, "blocks": []} for page in pages], reference_blocks, pages)


def assert_website_destinations(document: dict) -> None:
    try:
        validate_website_destinations(document)
    except ValueError as error:
        raise NuvlyError(str(error), 422, "INVALID_DESTINATION") from error

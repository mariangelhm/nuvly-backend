"""Owner-scoped business profiles. Draft references and immutable public revisions."""

import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    ValidationError,
    field_validator,
    model_validator,
)

from app.core.errors import NuvlyError
from app.core.utils import new_id, utc_now_iso
from app.modules.domain.destinations import normalize_phone, safe_legacy_href, valid_email
from app.modules.domain.repository import DomainRepository

CAPABILITIES = json.loads(Path(__file__).with_name("business_capabilities.json").read_text(encoding="utf-8"))
COLLECTION = "business_profiles"
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
DAY_LABELS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")
COUNTRIES = frozenset(
    "AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW".split()
)
CURRENCIES = frozenset(
    "AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BOV BRL BSD BTN BWP BYN BZD CAD CDF CHE CHF CHW CLF CLP CNY COP COU CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MXV MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SLL SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD USN UYI UYU UYW UZS VED VES VND VUV WST XAF XAG XAU XBA XBB XBC XBD XCD XDR XOF XPD XPF XPT XSU XTS XUA XXX YER ZAR ZMW ZWG ZWL".split()
)
Text = Annotated[str, Field(strict=True, max_length=4000)]
Identifier = Annotated[str, Field(strict=True, min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_-]+$")]


class ProfileModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def validate_url(value, media=False):
    from app.modules.media.library import asset_id, canonical_url

    if asset_id(value):
        return canonical_url(value)
    if not value:
        return value
    if not safe_legacy_href(value) or not (
        value.startswith(("https://", "http://")) or (media and value.startswith("/static/uploads/"))
    ):
        raise ValueError("Utiliza un enlace web válido o una imagen de la biblioteca.")
    return value


class Interval(ProfileModel):
    start: Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]
    end: Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]
    nextDay: StrictBool = False

    @model_validator(mode="after")
    def duration(self):
        if (self.end <= self.start) != self.nextDay or self.end == self.start:
            raise ValueError("El cierre debe ser posterior; indica el día siguiente al cruzar medianoche.")
        return self


class DayHours(ProfileModel):
    mode: Literal["closed", "intervals", "allDay"] = "closed"
    intervals: Annotated[list[Interval], Field(max_length=12)] = Field(default_factory=list)

    @model_validator(mode="after")
    def consistent(self):
        if (self.mode == "intervals") != bool(self.intervals):
            raise ValueError("Configura intervalos solo para un día abierto con horario.")
        return self


Hours = dict[str, DayHours]


def validate_hours(hours):
    spans = []
    for day, spec in hours.items():
        if day not in DAYS:
            raise ValueError("Día de la semana inválido.")
        offset = DAYS.index(day) * 1440
        if spec.mode == "allDay":
            spans.append((offset, offset + 1440))
        for interval in spec.intervals:

            def minute(value):
                hour, minute_value = map(int, value.split(":"))
                return hour * 60 + minute_value

            spans.append(
                (offset + minute(interval.start), offset + minute(interval.end) + (1440 if interval.nextDay else 0))
            )
    cyclic = sorted(spans + [(start + 10080, end + 10080) for start, end in spans])
    if any(end > next_start for (_, end), (next_start, _) in zip(cyclic, cyclic[1:])):
        raise ValueError("Los intervalos se superponen, incluso entre días consecutivos.")
    return hours


class Contact(ProfileModel):
    phone: Annotated[str, Field(max_length=40)] = ""
    whatsapp: Annotated[str, Field(max_length=40)] = ""
    email: Annotated[str, Field(max_length=254)] = ""

    @field_validator("phone", "whatsapp")
    @classmethod
    def phone_valid(cls, value):
        if value and not normalize_phone(value):
            raise ValueError("Usa un teléfono internacional válido con código de país.")
        return value

    @field_validator("email")
    @classmethod
    def email_valid(cls, value):
        if value and not valid_email(value):
            raise ValueError("Correo comercial inválido.")
        return value


class MediaPresentation(ProfileModel):
    alt: Annotated[str, Field(max_length=500)] | None = None
    decorative: bool = False


class Location(Contact):
    id: Identifier
    name: Annotated[str, Field(min_length=1, max_length=120)]
    country: Annotated[str, Field(max_length=2)] = ""
    region: Text = ""
    city: Text = ""
    address: Text = ""
    postalCode: Annotated[str, Field(max_length=40)] = ""
    details: Text = ""
    latitude: Annotated[float | None, Field(ge=-90, le=90, allow_inf_nan=False)] = None
    longitude: Annotated[float | None, Field(ge=-180, le=180, allow_inf_nan=False)] = None
    mapUrl: Annotated[str, Field(max_length=2048)] = ""
    image: Annotated[str, Field(max_length=2048)] = ""
    imagePresentation: MediaPresentation = Field(default_factory=MediaPresentation)
    hoursMode: Literal["inherit", "custom", "hidden"] = "inherit"
    hours: Hours = Field(default_factory=dict)
    enabled: StrictBool = True
    order: Annotated[StrictInt, Field(ge=0)] = 0

    @field_validator("name")
    @classmethod
    def name_valid(cls, value):
        if not value.strip():
            raise ValueError("Escribe el nombre de la sucursal.")
        return value

    @field_validator("mapUrl")
    @classmethod
    def map_valid(cls, value):
        return validate_url(value)

    @field_validator("image")
    @classmethod
    def image_valid(cls, value):
        return validate_url(value, media=True)

    @field_validator("country")
    @classmethod
    def country_valid(cls, value):
        if value and value not in COUNTRIES:
            raise ValueError("País ISO inválido.")
        return value

    @field_validator("hours")
    @classmethod
    def hours_valid(cls, value):
        return validate_hours(value)

    @model_validator(mode="after")
    def coordinates(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Configura ambas coordenadas o ninguna.")
        return self


class SocialLink(ProfileModel):
    id: Identifier
    platform: Literal["instagram", "facebook", "tiktok", "linkedin", "youtube", "pinterest", "x", "other"]
    label: Annotated[str, Field(max_length=120)] = ""
    url: Annotated[str, Field(min_length=1, max_length=2048)]
    enabled: StrictBool = True
    order: Annotated[StrictInt, Field(ge=0)] = 0

    @field_validator("url")
    @classmethod
    def url_valid(cls, value):
        return validate_url(value)


class Regional(ProfileModel):
    country: Annotated[str, Field(max_length=2)] = ""
    language: Annotated[str, Field(max_length=80)] = "es"
    currency: Annotated[str, Field(max_length=3)] = "CLP"
    timezone: Annotated[str, Field(max_length=100)] = "America/Santiago"
    dateLocale: Annotated[str, Field(max_length=80)] = "es-CL"
    numberLocale: Annotated[str, Field(max_length=80)] = "es-CL"

    @field_validator("country")
    @classmethod
    def country_valid(cls, value):
        return Location.country_valid(value)

    @field_validator("currency")
    @classmethod
    def currency_valid(cls, value):
        if value not in CURRENCIES:
            raise ValueError("Moneda ISO inválida.")
        return value

    @field_validator("language", "dateLocale", "numberLocale")
    @classmethod
    def locale_valid(cls, value):
        if not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", value):
            raise ValueError("Utiliza una etiqueta de idioma BCP 47.")
        return value

    @field_validator("timezone")
    @classmethod
    def timezone_valid(cls, value):
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError, ValueError:
            raise ValueError("Zona horaria IANA inválida.") from None
        return value


class Legal(ProfileModel):
    name: Text = ""
    country: Annotated[str, Field(max_length=2)] = ""
    taxType: Annotated[str, Field(max_length=80)] = ""
    taxId: Annotated[str, Field(max_length=120)] = ""

    @field_validator("country")
    @classmethod
    def country_valid(cls, value):
        return Location.country_valid(value)


class BusinessProfile(Contact):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    shortName: Annotated[str, Field(max_length=80)] = ""
    shortDescription: Annotated[str, Field(max_length=500)] = ""
    description: Text = ""
    industry: Annotated[str, Field(max_length=120)] = ""
    logo: Annotated[str, Field(max_length=2048)] = ""
    logoPresentation: MediaPresentation = Field(default_factory=MediaPresentation)
    websiteUrl: Annotated[str, Field(max_length=2048)] = ""
    whatsappMessage: Annotated[str, Field(max_length=1000)] = ""
    serviceMode: Literal["physical", "online", "home", "mixed"] = "online"
    primaryLocationId: Identifier | None = None
    locations: Annotated[list[Location], Field(max_length=200)] = Field(default_factory=list)
    hours: Hours = Field(default_factory=dict)
    socialLinks: Annotated[list[SocialLink], Field(max_length=100)] = Field(default_factory=list)
    regional: Regional = Field(default_factory=Regional)
    legal: Legal = Field(default_factory=Legal)
    status: Literal["active", "archived"] = "active"

    @field_validator("name")
    @classmethod
    def name_valid(cls, value):
        if not value.strip():
            raise ValueError("Escribe el nombre comercial.")
        return value

    @field_validator("logo")
    @classmethod
    def logo_valid(cls, value):
        return validate_url(value, media=True)

    @field_validator("websiteUrl")
    @classmethod
    def website_valid(cls, value):
        return validate_url(value)

    @field_validator("hours")
    @classmethod
    def hours_valid(cls, value):
        return validate_hours(value)

    @model_validator(mode="after")
    def associations(self):
        for items in (self.locations, self.socialLinks):
            if len({item.id for item in items}) != len(items):
                raise ValueError("Los identificadores de cada colección deben ser únicos.")
        if self.primaryLocationId and not any(
            item.id == self.primaryLocationId and item.enabled for item in self.locations
        ):
            raise ValueError(
                "La sucursal principal debe existir y estar activa; desmarca la principal antes de retirarla."
            )
        return self


class CreateBusiness(ProfileModel):
    # Client-generated persistent request ID prevents duplicate profiles after retry.
    requestId: Identifier
    profile: BusinessProfile


class UpdateBusiness(ProfileModel):
    expectedUpdatedAt: Annotated[str, Field(min_length=1, max_length=80)]
    profile: BusinessProfile


def merge_profile_update(current, submitted):
    """Omission preserves values; explicit blanks/empty collections remain edits."""
    merged = {key: deepcopy(current[key]) for key in BusinessProfile.model_fields if key in current}
    for key in submitted.model_fields_set:
        value = getattr(submitted, key)
        if key in ("regional", "legal"):
            patch = value.model_dump(mode="json", exclude_unset=True)
            merged[key] = {**merged.get(key, {}), **patch} if patch else value.model_dump(mode="json")
        elif key in ("locations", "socialLinks"):
            existing = {item["id"]: item for item in merged.get(key, [])}
            items = []
            for item in value:
                patch = item.model_dump(mode="json", exclude_unset=True)
                # An explicitly supplied schedule replaces that schedule. Its
                # complete validated day states distinguish closed/24h/intervals.
                if key == "locations" and "hours" in item.model_fields_set:
                    patch["hours"] = item.model_dump(mode="json")["hours"]
                items.append({**deepcopy(existing.get(item.id, {})), **patch})
            merged[key] = items
        else:
            merged[key] = submitted.model_dump(mode="json")[key]
    try:
        return BusinessProfile.model_validate(merged)
    except ValidationError as error:
        message = error.errors(include_input=False)[0]["msg"]
        raise NuvlyError(f"Revisa el perfil del negocio: {message}", 422, "BUSINESS_PROFILE_INVALID") from None


class BusinessProfileService:
    def __init__(self, repository=None):
        self.repository = repository or DomainRepository()

    def get(self, profile_id, owner_id, *, active=False):
        profile = self.repository.find_document(COLLECTION, {"id": profile_id, "ownerId": owner_id})
        if not owner_id or not profile:
            raise NuvlyError("No se encontró el negocio.", 404, "BUSINESS_NOT_FOUND")
        if active and profile["status"] != "active":
            raise NuvlyError("Selecciona un negocio activo.", 409, "BUSINESS_ARCHIVED")
        return profile

    def list(self, owner_id, limit=50, skip=0):
        return self.repository.find_documents(COLLECTION, {"ownerId": owner_id}, limit=limit, skip=skip)

    def create(self, payload, owner_id):
        if not owner_id:
            raise NuvlyError("Inicia sesión.", 401, "AUTH_REQUIRED")
        existing = self.repository.find_document(COLLECTION, {"ownerId": owner_id, "requestId": payload.requestId})
        data = payload.profile.model_dump(mode="json")
        if existing:
            if any(existing.get(key) != value for key, value in data.items()):
                raise NuvlyError(
                    "Esta creación ya fue guardada; recarga tus negocios.", 409, "BUSINESS_REQUEST_CONFLICT"
                )
            return existing
        now = utc_now_iso()
        document = {
            **data,
            "id": new_id("biz"),
            "ownerId": owner_id,
            "requestId": payload.requestId,
            "version": 1,
            "createdAt": now,
            "updatedAt": now,
        }
        from app.modules.media.library import referenced_ids, validate_references

        validate_references(document, owner_id)
        if referenced_ids(document):
            document["mediaAssetIds"] = sorted(referenced_ids(document))
        stored = self.repository.insert_business_profile(document)
        if any(stored.get(key) != value for key, value in data.items()):
            raise NuvlyError("La solicitud ya existe con otros datos.", 409, "BUSINESS_REQUEST_CONFLICT")
        return stored

    def update(self, profile_id, payload, owner_id):
        current = self.get(profile_id, owner_id)
        if current["updatedAt"] != payload.expectedUpdatedAt:
            raise NuvlyError(
                "El negocio cambió en otra sesión. Recarga antes de guardar.", 409, "BUSINESS_VERSION_CONFLICT"
            )
        profile = merge_profile_update(current, payload.profile)
        removed = {item["id"] for item in current.get("locations", [])} - {item.id for item in profile.locations}
        if removed:
            sites = self.repository.find_documents(
                "customer_websites", {"businessProfileId": profile_id, "ownerId": owner_id}, limit=0
            )
            for site in sites:
                blocks = list(site.get("blocks") or []) + [
                    block for page in site.get("pages") or [] for block in page.get("blocks", [])
                ]
                for block in blocks:
                    for binding in (block.get("settings") or {}).get("businessBindings", {}).values():
                        if binding.get("mode") != "inherit":
                            continue
                        referenced = set(binding.get("locationIds") or []) | (
                            {binding["locationId"]} if binding.get("locationId") else set()
                        )
                        if removed & referenced:
                            raise NuvlyError(
                                "Una sucursal eliminada está seleccionada en una web. Desactívala o cambia primero esa selección; las publicaciones se conservan.",
                                409,
                                "BUSINESS_LOCATION_IN_USE",
                            )
        # Archival retains all references and published snapshots. No deletion cascade.
        document = {
            **current,
            **profile.model_dump(mode="json"),
            "updatedAt": utc_now_iso(),
            "version": current["version"] + 1,
        }
        from app.modules.media.library import referenced_ids, validate_references

        validate_references(document, owner_id)
        if referenced_ids(document) or "mediaAssetIds" in current:
            document["mediaAssetIds"] = sorted(referenced_ids(document))
        return self.repository.replace_document(
            COLLECTION,
            profile_id,
            document,
            "No se encontró el negocio.",
            "BUSINESS_NOT_FOUND",
            "No se pudo guardar.",
            expected_updated_at=current["updatedAt"],
        )

    def public_revision(self, document):
        profile_id = document.get("businessProfileId")
        if not profile_id:
            return None
        profile = self.get(profile_id, document.get("ownerId"))
        return self.public_revision_from_profile(profile)

    @staticmethod
    def public_revision_from_profile(profile):
        return public_business_data(profile)


def public_business_data(profile):
    if not isinstance(profile, dict):
        return {}
    public = {
        key: deepcopy(value)
        for key, value in profile.items()
        if key in BusinessProfile.model_fields and key not in {"legal", "status"}
    }
    public["locations"] = [
        {key: deepcopy(value) for key, value in item.items() if key in Location.model_fields}
        for item in public.get("locations", [])
        if isinstance(item, dict) and item.get("enabled", True)
    ]
    for location in public["locations"]:
        if location.get("hoursMode") != "custom":
            location["hours"] = {}
    public["socialLinks"] = [
        {key: deepcopy(value) for key, value in item.items() if key in SocialLink.model_fields}
        for item in public.get("socialLinks", [])
        if isinstance(item, dict) and item.get("enabled", True)
    ]
    if "version" in profile:
        public["version"] = profile["version"]
    return public


def validate_business_bindings(block):
    settings = block.get("settings") or {}
    if not isinstance(settings, dict):
        raise ValueError("La configuración debe ser un objeto.")
    bindings = settings.get("businessBindings", {})
    if not isinstance(bindings, dict):
        raise ValueError("La configuración de herencia debe ser un objeto.")
    if not bindings:
        return
    # Bindings unsupported by the active variant remain dormant, so changing a
    # variant never discards the owner's prior choices.
    fields = {}
    for identity, capabilities in CAPABILITIES.items():
        if identity.startswith(f"{block.get('type')}:"):
            for key, spec in capabilities.items():
                if key not in fields:
                    fields[key] = {"sources": [], "hide": False}
                fields[key]["sources"] = list(set(fields[key]["sources"] + spec["sources"]))
                fields[key]["hide"] = fields[key]["hide"] or spec["hide"]
    for field, binding in bindings.items():
        if field not in fields or not isinstance(binding, dict):
            raise ValueError("La variante no admite esta propiedad global.")
        if set(binding) - {"mode", "source", "locationId", "locationIds"}:
            raise ValueError("Configuración global desconocida.")
        mode = binding.get("mode")
        if mode not in ("inherit", "custom", "hidden") or (mode == "hidden" and not fields[field]["hide"]):
            raise ValueError("Estado de herencia inválido.")
        if mode == "inherit" and binding.get("source") not in fields[field]["sources"]:
            raise ValueError("Fuente global no compatible con la variante.")
        for key in ("locationId", "locationIds"):
            value = binding.get(key)
            if value is None:
                continue
            if key == "locationIds" and not isinstance(value, list):
                raise ValueError("Selecciona sucursales mediante una lista de identificadores.")
            ids = value if key == "locationIds" and isinstance(value, list) else [value]
            if len(ids) > 200 or any(
                not isinstance(item, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", item) for item in ids
            ):
                raise ValueError("Referencias de sucursal inválidas.")


def validate_business_references(document, profile):
    ids = {item["id"] for item in (profile or {}).get("locations", [])}
    for block in list(document.get("blocks") or []) + [
        b for page in document.get("pages") or [] for b in page.get("blocks", [])
    ]:
        validate_business_bindings(block)
        for binding in (block.get("settings") or {}).get("businessBindings", {}).values():
            if binding.get("mode") != "inherit":
                continue
            if not profile:
                raise NuvlyError(
                    "Asocia un negocio antes de usar su información.", 422, "BUSINESS_ASSOCIATION_REQUIRED"
                )
            selected = (binding.get("locationIds") or []) + (
                [binding["locationId"]] if binding.get("locationId") else []
            )
            if any(item not in ids for item in selected):
                raise NuvlyError(
                    "Revisa las sucursales seleccionadas al cambiar de negocio.", 422, "BUSINESS_LOCATION_NOT_FOUND"
                )


def hours_text(hours, timezone):
    rows = []
    for day, label in zip(DAYS, DAY_LABELS):
        if day not in hours:
            continue
        spec = hours[day]
        value = (
            "Cerrado"
            if spec["mode"] == "closed"
            else "24 horas"
            if spec["mode"] == "allDay"
            else ", ".join(
                f"{i['start']}–{i['end']}" + (" (+1 día)" if i.get("nextDay") else "") for i in spec["intervals"]
            )
        )
        rows.append(f"{label}: {value}")
    return "; ".join(rows) + (f" ({timezone})" if rows and timezone else "")


def business_source(profile, source, binding):
    if not profile:
        return ""
    locations = sorted(
        (item for item in profile.get("locations", []) if item.get("enabled", True)), key=lambda i: i["order"]
    )
    location = next(
        (item for item in locations if item["id"] == (binding.get("locationId") or profile.get("primaryLocationId"))),
        {},
    )

    def address(item):
        return ", ".join(item.get(key, "") for key in ("address", "city", "region", "country") if item.get(key))

    def hours(item):
        return hours_text(
            item.get("hours", {})
            if item.get("hoursMode") == "custom"
            else {}
            if item.get("hoursMode") == "hidden"
            else profile.get("hours", {}),
            profile.get("regional", {}).get("timezone", ""),
        )

    contact = location if binding.get("locationId") else profile
    phone, whatsapp = normalize_phone(contact.get("phone")), normalize_phone(contact.get("whatsapp"))
    social = sorted(
        (item for item in profile.get("socialLinks", []) if item.get("enabled", True)), key=lambda i: i["order"]
    )
    values = {
        "currency": profile.get("regional", {}).get("currency", ""),
        "phone": contact.get("phone", ""),
        "whatsapp": contact.get("whatsapp", ""),
        "email": contact.get("email", ""),
        "phoneUrl": f"tel:+{phone}" if phone else "",
        "whatsappUrl": f"https://wa.me/{whatsapp}"
        + ("?text=" + quote(profile["whatsappMessage"], safe="~()*!.'-") if profile.get("whatsappMessage") else "")
        if whatsapp
        else "",
        "emailUrl": f"mailto:{contact['email']}" if contact.get("email") else "",
        "address": address(location),
        "hours": "" if binding.get("locationId") and not location else hours(location),
        "socialLinks": "\n".join(f"{item.get('label') or item['platform']}|{item['url']}" for item in social),
    }
    for platform in ("instagram", "tiktok"):
        values[platform] = next((item["url"] for item in social if item["platform"] == platform), "")
    values["contactDetails"] = "\n".join(
        f"{label}|{value}"
        for label, value in (
            ("Teléfono", contact.get("phone")),
            ("WhatsApp", contact.get("whatsapp")),
            ("Correo", contact.get("email")),
            ("Dirección", values["address"]),
            ("Horarios", values["hours"]),
        )
        if value
    )
    if source == "locations":
        return [
            {**item, "address": address(item), "hoursText": hours(item)}
            for item in locations
            if binding.get("locationIds") is None or item["id"] in binding["locationIds"]
        ]
    return values.get(source, profile.get(source, ""))

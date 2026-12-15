"""Commercial URLs from public catalog records, using only the configured origin."""

from urllib.parse import quote, urlsplit
from xml.etree.ElementTree import Element, SubElement, tostring

from app.core.errors import NuvlyError
from app.modules.domain.commercial_availability import product_enabled


def build_commercial_sitemap(origin, websites=(), invitations=()):
    base = urlsplit(origin or "")
    if (
        base.scheme not in {"https", "http"}
        or not base.netloc
        or base.username
        or base.password
        or base.path not in {"", "/"}
        or base.query
        or base.fragment
    ):
        raise NuvlyError("El origen comercial no esta configurado.", 503, "SITEMAP_ORIGIN_UNAVAILABLE")
    root = Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
    paths = ["/", "/contact"]
    if product_enabled("website"):
        paths.append("/catalogo/webs")
    if product_enabled("invitation"):
        paths.append("/catalogo/invitaciones")
    for prefix, records in [("/catalogo/webs/", websites), ("/catalogo/invitaciones/", invitations)]:
        if not product_enabled("website" if prefix == "/catalogo/webs/" else "invitation"):
            continue
        for record in records:
            if record.get("slug") and (record.get("metadata") or {}).get("catalogVisible") is not False:
                paths.append(prefix + quote(record["slug"], safe=""))
    for path in dict.fromkeys(paths):
        SubElement(SubElement(root, "url"), "loc").text = f"{base.scheme}://{base.netloc}{path}"
    return tostring(root, encoding="utf-8", xml_declaration=True)

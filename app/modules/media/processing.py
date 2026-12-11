"""Bounded raster processing and conservative, non-interactive PDF inspection."""

import warnings
from collections import deque
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf import PdfReader, apply_configuration
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, StreamObject

from app.core.errors import NuvlyError
from app.modules.domain.destinations import safe_legacy_href


def image_variants(content, content_type):
    expected = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}[content_type]
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content), formats=[expected]) as image:
                if image.format != expected or image.width * image.height > 40_000_000 or max(image.size) > 20000:
                    raise ValueError("Image resource limit")
                image.verify()
            with Image.open(BytesIO(content), formats=[expected]) as source:
                if getattr(source, "n_frames", 1) != 1:
                    raise ValueError("Animated images are not supported")
                image = ImageOps.exif_transpose(source)
                image.load()
                image = image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB")
                width, height = image.size
                variants = {}
                targets = [("display", 1920), ("thumbnail", 320)]
                if max(image.size) > 960:
                    targets.append(("medium", 960))
                for name, maximum in targets:
                    resized = image.copy()
                    resized.thumbnail((maximum, maximum), Image.Resampling.LANCZOS)
                    stream = BytesIO()
                    resized.save(stream, format="WEBP", quality=85, method=4, lossless=resized.mode == "RGBA", exif=b"")
                    variants[name] = {
                        "content": stream.getvalue(),
                        "width": resized.width,
                        "height": resized.height,
                        "mimeType": "image/webp",
                        "extension": "webp",
                    }
                return width, height, variants
    except (
        ValueError,
        SyntaxError,
        OSError,
        UnidentifiedImageError,
        Image.DecompressionBombWarning,
        Image.DecompressionBombError,
    ) as exc:
        raise NuvlyError(
            "La imagen está dañada o supera los límites de dimensiones. Usa JPEG, PNG o WebP estáticos.",
            400,
            "INVALID_IMAGE",
        ) from exc


@apply_configuration(
    maximum_declared_stream_length=8 * 1024 * 1024,
    array_based_stream_maximum_output_length=8 * 1024 * 1024,
    jbig2_maximum_output_length=8 * 1024 * 1024,
    lzw_maximum_output_length=8 * 1024 * 1024,
    run_length_maximum_output_length=8 * 1024 * 1024,
    zlib_maximum_output_length=8 * 1024 * 1024,
    stream_decoding_work_maximum_length=64 * 1024 * 1024,
    disable_legacy_handling=True,
)
def inspect_pdf(content):
    try:
        if not content.startswith(b"%PDF-") or not content.rstrip().endswith(b"%%EOF"):
            raise ValueError("Invalid PDF envelope")
        reader = PdfReader(
            BytesIO(content), strict=True, root_object_recovery_limit=1000, xref_stream_maximum_entries=100000
        )
        if reader.is_encrypted:
            raise ValueError("Encrypted PDF")
        root = reader.trailer["/Root"]
        if not 1 <= int(root["/Pages"]["/Count"]) <= 500:
            raise ValueError("Page limit")
        queue = deque([root])
        visited = set()
        decoded = 0
        count = 0
        forbidden = {
            "/JS",
            "/JavaScript",
            "/AA",
            "/OpenAction",
            "/Launch",
            "/EmbeddedFiles",
            "/EmbeddedFile",
            "/Filespec",
            "/RichMedia",
            "/XFA",
            "/AcroForm",
        }
        while queue:
            node = queue.popleft()
            key = (node.idnum, node.generation) if isinstance(node, IndirectObject) else id(node)
            if key in visited:
                continue
            visited.add(key)
            count += 1
            if count > 30000:
                raise ValueError("Object limit")
            if isinstance(node, IndirectObject):
                node = node.get_object()
            if isinstance(node, DictionaryObject):
                if forbidden.intersection(node.keys()) or node.get("/S") not in (
                    None,
                    "/URI",
                    "/GoTo",
                    "/Transparency",
                ):
                    raise ValueError("Interactive PDF content")
                if "/URI" in node and not safe_legacy_href(node["/URI"]):
                    raise ValueError("Unsafe PDF link")
                queue.extend(node.values())
            elif isinstance(node, ArrayObject):
                queue.extend(node)
            if isinstance(node, StreamObject):
                decoded += len(node.get_data())
                if decoded > 64 * 1024 * 1024:
                    raise ValueError("Decoded stream limit")
        pages = len(reader.pages)
        if not 1 <= pages <= 500:
            raise ValueError("Page limit")
        return pages
    except Exception as exc:
        raise NuvlyError(
            "PDF inválido, interactivo, cifrado o demasiado complejo. Usa un PDF estático sin formularios ni archivos adjuntos.",
            400,
            "INVALID_PDF",
        ) from exc

"""Prepare local template photographs through the existing media processor.

Print one JSON record per asset to stdout. Originals are read-only; no network,
SDK, generated reports, application startup or database access is involved.
Occupied stale/partial output sets are refused rather than overwritten.
"""

import argparse
import hashlib
import json
import sys
from io import BytesIO
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MIME_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}
SUFFIXES = {"display": ".webp", "medium": "-medium.webp", "thumbnail": "-thumbnail.webp"}


def _source_dimensions(content: bytes, content_type: str) -> tuple[int, int]:
    with Image.open(BytesIO(content), formats=[FORMATS[content_type]]) as image:
        image.verify()
    with Image.open(BytesIO(content), formats=[FORMATS[content_type]]) as image:
        width, height = image.size
        orientation = image.getexif().get(274)
    return (height, width) if orientation in (5, 6, 7, 8) else (width, height)


def _target(output: Path, stem: str, variant: str) -> Path:
    candidate = output / (stem + SUFFIXES[variant])
    if candidate.is_symlink() or not candidate.resolve().is_relative_to(output):
        raise ValueError(f"Output path escapes the destination: {candidate.name}")
    return candidate


def _existing_variant(target: Path, width: int, height: int, maximum: int) -> dict:
    content = target.read_bytes()
    with Image.open(BytesIO(content), formats=["WEBP"]) as image:
        actual = image.size
        image.verify()
    ratio = min(1.0, maximum / max(width, height))
    # Pillow rounds thumbnail dimensions; tolerate its one-pixel rounding only.
    if abs(actual[0] - width * ratio) > 1 or abs(actual[1] - height * ratio) > 1:
        raise ValueError(f"Existing derivative dimensions do not match its source: {target.name}")
    return {"file": target.name, "bytes": len(content), "width": actual[0], "height": actual[1]}


def prepare_asset(source: Path, output: Path) -> dict:
    from app.modules.media.processing import image_variants

    source = source.resolve()
    output = output.resolve()
    if source.parent == output:
        raise ValueError("Source and output directories must differ")
    content_type = MIME_TYPES.get(source.suffix.lower())
    if not content_type:
        raise ValueError(f"Unsupported source type: {source.name}")
    source_modified = source.stat().st_mtime_ns
    content = source.read_bytes()
    width, height = _source_dimensions(content, content_type)
    maxima = {"display": 1920, "thumbnail": 320}
    if max(width, height) > 960:
        maxima["medium"] = 960
    targets = {name: _target(output, source.stem, name) for name in maxima}
    if any(target == source for target in targets.values()):
        raise ValueError("A derivative cannot replace its source")
    existing = [target for target in targets.values() if target.exists()]
    reused = bool(existing)
    if existing:
        if len(existing) != len(targets) or any(
            not target.is_file() or target.stat().st_mtime_ns < source_modified for target in existing
        ):
            raise FileExistsError(
                f"Occupied stale/partial derivatives for {source.name}; use a clean output directory or versioned stem"
            )
        variants = {name: _existing_variant(target, width, height, maxima[name]) for name, target in targets.items()}
    else:
        # The application remains the single authority for sizing, quality,
        # orientation, format validation, transparency and metadata removal.
        width, height, processed = image_variants(content, content_type)
        if set(processed) != set(targets):
            raise ValueError("Media processor returned an unexpected variant set")
        if source.stat().st_mtime_ns != source_modified:
            raise ValueError(f"Source changed while processing: {source.name}")
        output.mkdir(parents=True, exist_ok=True)
        created = []
        variants = {}
        try:
            for name, version in processed.items():
                target = _target(output, source.stem, name)
                with target.open("xb") as stream:
                    created.append(target)
                    stream.write(version["content"])
                variants[name] = {
                    "file": target.name,
                    "bytes": len(version["content"]),
                    "width": version["width"],
                    "height": version["height"],
                }
        except BaseException:
            # Only files created by this attempt may be removed on failure.
            for target in created:
                if target.resolve().is_relative_to(output):
                    target.unlink(missing_ok=True)
            raise
    return {
        "source": source.relative_to(output).as_posix() if source.is_relative_to(output) else source.name,
        "sourceSha256": hashlib.sha256(content).hexdigest(),
        "sourceBytes": len(content),
        "width": width,
        "height": height,
        "reused": reused,
        "variants": variants,
    }


def prepare_directory(source_dir: Path, output_dir: Path):
    source = source_dir.resolve()
    output = output_dir.resolve()
    if source == output:
        raise ValueError("Source and output directories must differ")
    if not source.is_dir():
        raise ValueError("Source directory does not exist")
    originals = sorted(path for path in source.iterdir() if path.is_file() and path.suffix.lower() in MIME_TYPES)
    if not originals:
        raise ValueError("Source directory has no supported photographs")
    names = [(path.stem + suffix).casefold() for path in originals for suffix in SUFFIXES.values()]
    if len(set(names)) != len(names):
        raise ValueError("Source photographs contain conflicting derivative names")
    for original in originals:
        yield prepare_asset(original, output)


def main() -> int:
    from app.core.errors import NuvlyError

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    arguments = parser.parse_args()
    try:
        for result in prepare_directory(arguments.source_dir, arguments.output_dir):
            print(json.dumps(result, ensure_ascii=False), flush=True)
    except (OSError, ValueError, NuvlyError) as error:
        print(f"Template asset preparation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    raise SystemExit(main())

"""Adapt original collection photographs to the existing media processor."""

import argparse
import json
import re
from pathlib import Path

from prepare_template_assets import prepare_asset

parser = argparse.ArgumentParser()
parser.add_argument("slug")
args = parser.parse_args()
if not re.fullmatch(r"[a-z]+", args.slug):
    raise ValueError("Invalid collection slug")
frontend = Path(__file__).resolve().parents[2] / "wedding_invitations_catalog"
output = frontend / "public/assets/beauty-collection" / args.slug
provenance = json.loads((output / "originals/provenance.json").read_text(encoding="utf-8-sig"))
assets = {}
for name, origin in sorted(provenance.items()):
    record = prepare_asset(output / "originals" / f"{name}.png", output)
    url = f"/assets/beauty-collection/{args.slug}/"
    variants = {
        key: {"url": url + value["file"], "width": value["width"], "height": value["height"], "bytes": value["bytes"]}
        for key, value in record["variants"].items()
    }
    assets[name] = {
        "url": variants["display"]["url"],
        "alt": origin.get(
            "alt", name.replace("-", " ").capitalize() + " · Fotografía original de demostración generada por IA."
        ),
        "width": record["width"],
        "height": record["height"],
        "source": url + record["source"],
        "sourceSha256": record["sourceSha256"],
        "variants": variants,
        "focalPoint": {"x": 50, "y": 50},
        "provenance": origin,
        "usage": "Original AI-generated demonstration asset for this template; customers may retain, replace or remove it. Not a real customer result, verified endorsement or real-business photograph.",
    }
target = frontend / "src/modules/catalog/templates/web/beauty" / f"{args.slug}Assets.json"
target.write_text(json.dumps({"assets": assets}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"{args.slug}: {len(assets)} original photographs optimized with the existing media processor")

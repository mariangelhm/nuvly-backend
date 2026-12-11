"""Offline export/verify/recover; outputs are new files, never database writes."""

import argparse
import json
import sys
from pathlib import Path


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.modules.domain.collection_recovery import create_recovery_package, open_recovery_package

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["export", "verify", "recover"])
    parser.add_argument("--input", required=True)
    parser.add_argument("--output")
    parser.add_argument("--site", required=True)
    parser.add_argument("--reader-version", type=int, default=1)
    args = parser.parse_args()
    source = json.loads(Path(args.input).read_text(encoding="utf-8"))
    if args.mode == "export":
        if source["document"].get("id") != args.site:
            raise ValueError("El sitio de entrada no coincide.")
        result = create_recovery_package(source["document"], source["snapshots"])
    else:
        result = open_recovery_package(source, expected_site_id=args.site, reader_version=args.reader_version)
    if args.mode != "verify":
        if not args.output or Path(args.output).resolve() == Path(args.input).resolve():
            raise ValueError("Indica un archivo nuevo de salida; el original nunca se sobrescribe.")
        with Path(args.output).open("x", encoding="utf-8") as target:
            json.dump(result, target, ensure_ascii=False, indent=2)
    print(
        json.dumps(
            {
                "mode": args.mode,
                "site": args.site,
                "readerVersion": args.reader_version,
                "databaseWrites": 0,
                "status": "validated",
            }
        )
    )


if __name__ == "__main__":
    main()

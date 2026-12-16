"""Refresh committed API test inputs using the real frontend editor serializer."""

import argparse
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SLUGS = (
    "lumiere maison distrito muse serein miga savour ritual bonbon street-bite arista lexa norte forma "
    "calma vital impulso alba flora tierra aura atelier epoque prisma gala tempo agora patitas huella singular"
).split()
CUSTOMIZED = ["lumiere", "savour", "singular"]


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", type=Path, default=root.parent / "wedding_invitations_catalog")
    args = parser.parse_args()
    frontend = args.frontend.resolve()
    tasks = [(f"web-{slug}-01", False) for slug in SLUGS] + [(f"web-{slug}-01", True) for slug in CUSTOMIZED]

    def serialize(task):
        identifier, customized = task
        command = ["node", "scripts/template-fixture.mjs", identifier]
        if customized:
            command.append("--customize")
        result = subprocess.run(command, cwd=frontend, capture_output=True, encoding="utf-8", check=True, timeout=120)
        return identifier + (":customized" if customized else ""), json.loads(result.stdout)

    with ThreadPoolExecutor(max_workers=4) as pool:
        payloads = dict(pool.map(serialize, tasks))
    contracts = {}
    for name in ["commercialPolicy", "webComponentSchema"]:
        contracts[name] = json.loads(
            (frontend / "src/modules/studio/data" / (name + ".json")).read_text(encoding="utf-8")
        )
    commit = subprocess.run(
        ["git", "-c", f"safe.directory={frontend.as_posix()}", "-C", str(frontend), "rev-parse", "HEAD"],
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout.strip()
    output = root / "tests/fixtures/frontend_api_inputs.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(
            {"version": 1, "frontendCommit": commit, "contracts": contracts, "payloads": payloads},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(
        f"Exported {len(payloads)} real editor payloads and {len(contracts)} contracts ({output.stat().st_size} bytes)"
    )


if __name__ == "__main__":
    main()

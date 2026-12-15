"""Query OSV using only public package names/versions from the lockfile; no environment or credentials."""

import json
from pathlib import Path
from urllib.request import Request, urlopen


def main():
    root = Path(__file__).resolve().parents[1]
    packages = sorted(
        {
            tuple(line.strip().split("=="))
            for filename in ("requirements-lock.txt", "requirements-dev-lock.txt")
            for line in (root / filename).read_text().splitlines()
            if "==" in line and not line.startswith("#")
        }
    )
    payload = {
        "queries": [{"package": {"name": name, "ecosystem": "PyPI"}, "version": version} for name, version in packages]
    }
    request = Request(
        "https://api.osv.dev/v1/querybatch", json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
    )
    with urlopen(request, timeout=30) as response:
        results = json.load(response)["results"]
    findings = [
        {"package": name, "version": version, "vulnerabilities": result.get("vulns", [])}
        for (name, version), result in zip(packages, results, strict=True)
        if result.get("vulns")
    ]
    print(
        json.dumps(
            {
                "source": "https://api.osv.dev/v1/querybatch",
                "packages": len(packages),
                "findings": findings,
                "note": "Point-in-time advisory lookup, not a security certification.",
            }
        )
    )


if __name__ == "__main__":
    main()

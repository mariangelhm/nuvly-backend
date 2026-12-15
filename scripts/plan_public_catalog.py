"""Print a candidate index and explain command. Does not connect, execute or modify a database."""

import json


def main():
    print(
        json.dumps(
            {
                "collection": "website_templates",
                "candidateIndex": {
                    "name": "catalog_published_order",
                    "key": {"templateStatus": 1, "lastPublishedAt": -1},
                },
                "explainCommand": {
                    "explain": {
                        "find": "website_templates",
                        "filter": {
                            "templateStatus": "published",
                            "metadata.catalogVisible": {"$ne": False},
                            "publishedSnapshotId": {"$ne": None},
                        },
                        "sort": {"lastPublishedAt": -1},
                        "limit": 100,
                    },
                    "verbosity": "executionStats",
                },
                "review": [
                    "Candidate only: compare existing indexes and filtered queries before authorized creation.",
                    "Record winningPlan, keys/documents examined, returned count and sort stages in staging.",
                    "Visibility and snapshot predicates remain mandatory residual filters.",
                    "Retain existing indexes; measure plan/category/tag filters separately before adding indexes.",
                ],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

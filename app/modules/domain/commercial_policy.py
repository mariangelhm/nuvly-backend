"""Backend-owned policy for reviewed informational visuals and resource quotas.

Unknown modules and explicit commercial configurations retain their rules.
Customer documents, purchased extras and subscriptions are never migrated.
"""

import json
from pathlib import Path

POLICY = json.loads(Path(__file__).with_name("commercial_policy.json").read_text(encoding="utf-8"))


def informational_variant(component_code, variant_code):
    return variant_code in POLICY["visualVariants"].get(component_code, [])


def apply_website_visual_policy(component):
    if component.get("productType") != "website":
        return component
    for variant in component.get("variants", []):
        if informational_variant(component.get("componentCode"), variant.get("variantCode")):
            variant["variantTier"] = "core" if variant.get("variantTier") == "core" else "advanced"
            if not variant.get("pricingMode"):
                variant["includedInPlans"] = list(dict.fromkeys([*variant.get("includedInPlans", []), "plus", "pro"]))
                variant["canBeExtraInPlans"] = []
    tiers = [v.get("variantTier", "core") for v in component.get("variants", [])]
    if component.get("componentTier") == "premium" and "core" in tiers:
        component["componentTier"] = "core"
    elif component.get("componentTier") == "premium" and "advanced" in tiers:
        component["componentTier"] = "advanced"
    return component

from types import SimpleNamespace

import pytest

from scripts.provision_uat_users import validate_uat


@pytest.mark.parametrize(
    "name,status",
    [("nuvly_prod", "catalog_ready"), ("nuvly_dev", "catalog_ready"), ("nuvly_uat", "preparing"), ("nuvly_uat", None)],
)
def test_operator_provisioning_requires_a_prepared_uat(name, status):
    db = SimpleNamespace(
        name=name, uat_setup=SimpleNamespace(find_one=lambda query: {"status": status} if status else None)
    )
    with pytest.raises(ValueError, match="PREPARED_UAT_REQUIRED"):
        validate_uat(db)


def test_prepared_uat_can_be_provisioned():
    db = SimpleNamespace(
        name="nuvly_uat", uat_setup=SimpleNamespace(find_one=lambda query: {"status": "catalog_ready"})
    )
    validate_uat(db)

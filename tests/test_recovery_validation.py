from types import SimpleNamespace

import pytest

from scripts.validate_recovery import reserve_databases


def config(**overrides):
    return SimpleNamespace(
        **{
            "app_env": "development",
            "payments_environment": "integration",
            "payments_production_enabled": False,
            "mongodb_db_name": "application_database",
            **overrides,
        }
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"app_env": "production"},
        {"payments_environment": "production"},
        {"payments_production_enabled": True},
    ],
)
def test_recovery_rejects_production_before_connecting(overrides):
    with pytest.raises(ValueError):
        reserve_databases(config(**overrides), object(), "nuvly_validation_source01", "nuvly_validation_target01")


@pytest.mark.parametrize(
    "source,target",
    [
        ("application_database", "nuvly_validation_target01"),
        ("nuvly_validation_source01", "application_database"),
        ("nuvly_validation_source01", "nuvly_validation_source01"),
    ],
)
def test_recovery_requires_two_distinct_isolated_destinations(source, target):
    with pytest.raises(ValueError):
        reserve_databases(config(), object(), source, target)


@pytest.mark.parametrize("existing", ["nuvly_validation_source01", "nuvly_validation_target01"])
def test_recovery_never_writes_if_either_database_exists(existing):
    client = SimpleNamespace(list_database_names=lambda: [existing])
    with pytest.raises(ValueError, match="ALREADY_EXISTS"):
        reserve_databases(config(), client, "nuvly_validation_source01", "nuvly_validation_target01")

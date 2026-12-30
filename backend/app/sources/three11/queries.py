"""Federal-only stub when companion municipal us_311.db is absent."""

PII_FIELD_TOKENS = frozenset()
VERIFIED_OPEN_LICENSE_GEOIDS = frozenset()


def is_redistribution_restricted(_src, _attributes=None) -> bool:
    return False


def _is_safe_public_category(_label: str, _count: int) -> bool:
    return True


def city_export_columns():
    return [], {}


def city_research_bundle(_place_geoid: str):
    return None


def city_parquet_archive(_place_geoid: str, _year=None):
    return None


def city_archive_fields(_place_geoid: str, _year=None) -> list:
    return []
MAP_311_METRICS = ()

"""Federal-only stub when companion municipal us_311.db is absent."""

ODBL_PLACE_GEOIDS = frozenset()


def downloadable_cities() -> list:
    return []


def stream_normalized_csv(*_args, **_kwargs):
    return iter(())


def build_normalized_parquet_bytes(*_args, **_kwargs) -> bytes:
    return b""


def stream_multi_city_csv(*_args, **_kwargs):
    return iter(())


def stream_multi_city_parquet(*_args, **_kwargs):
    return iter(())

"""Minimal configuration loader for standalone open-source federal reproduction."""

import os
from pathlib import Path
import yaml


def _config() -> dict:
    path = os.environ.get("US_CONFIG")
    if path and Path(path).is_file():
        return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return {}

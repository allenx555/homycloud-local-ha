"""Load private per-home settings; never bundle these in the integration."""
from pathlib import Path

from .inventory import MAX_INVENTORY_BYTES, parse_json, require, validate_inventory


def load_runtime(path):
    with Path(path).open('rb') as source:
        raw = source.read(MAX_INVENTORY_BYTES + 1)
    require(len(raw) <= MAX_INVENTORY_BYTES, 'JSON size')
    return validate_inventory(parse_json(raw.decode('utf-8-sig')))

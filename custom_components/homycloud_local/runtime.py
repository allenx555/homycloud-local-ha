"""Load private per-home settings; never bundle these in the integration."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

from .inventory import MAX_INVENTORY_BYTES, parse_json, require, validate_inventory


def load_runtime(path):
    with Path(path).open('rb') as source:
        raw = source.read(MAX_INVENTORY_BYTES + 1)
    require(len(raw) <= MAX_INVENTORY_BYTES, 'JSON size')
    return validate_inventory(parse_json(raw.decode('utf-8-sig')))


def fingerprint(config):
    data = json.dumps(config, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def inventory_path(root, relative):
    """Constrain HA file selection, including symlink resolution, to its config root."""
    base = Path(root).resolve()
    path = (base / relative).resolve()
    require(path.is_relative_to(base) and path.suffix.lower() == '.json', 'inventory_path')
    require(path.relative_to(base).parts[0] not in ('custom_components', '.storage', 'deps'),
            'inventory_path')
    return path


def save_new(path, config):
    """Publish a fully written private file without ever replacing a previous one."""
    path = Path(path)
    data = json.dumps(validate_inventory(config), ensure_ascii=False, indent=2) + '\n'
    require(len(data.encode('utf-8')) <= MAX_INVENTORY_BYTES, 'JSON size')
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False,
                                     encoding='utf-8', newline='\n') as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        if os.name == 'nt':
            # Windows rename fails if the target exists, including on non-NTFS drives.
            temporary.rename(path)
        else:
            os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)

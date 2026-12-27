"""Assemble an offline HACS payload from standalone wheels built by native CI."""
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

from tools.runtime_install_plan import VERSION, inspect_wheel


def bundle_runtime(directory):
    payload = {}
    catalog = {'version': VERSION, 'targets': {}}
    for wheel in sorted(Path(directory).glob('*.whl')):
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
        expected = {'cp314-cp314-musllinux_1_2_' + arch for arch in ('aarch64', 'x86_64')}
        info = inspect_wheel(wheel, digest, expected)
        matching = set(info['tags']) & expected
        if len(matching) != 1:
            raise ValueError('Ambiguous platform in DDS wheel')
        tag = matching.pop()
        if tag in catalog['targets']:
            raise ValueError('Duplicate DDS platform')
        hashes = {}
        with ZipFile(wheel) as archive:
            for entry in archive.infolist():
                if entry.is_dir():
                    continue
                name = entry.filename
                allowed = ('cyclonedds/', 'cyclonedds.libs/', f'cyclonedds-{VERSION}.dist-info/')
                if (not name.startswith(allowed) or name in hashes or ':' in name
                        or '__pycache__' in name or name.endswith('.pyc')):
                    raise ValueError('Unexpected DDS wheel member')
                data = archive.read(entry)
                payload[f'_native/{tag}/{name}'] = data
                hashes[name] = hashlib.sha256(data).hexdigest()
        if ('cyclonedds/__init__.py' not in hashes
                or not any(n.startswith('cyclonedds/_clayer.') and n.endswith('.so') for n in hashes)):
            raise ValueError('Incomplete DDS runtime')
        catalog['targets'][tag] = {'wheel': wheel.name, 'sha256': digest, 'files': hashes}
    if not catalog['targets']:
        raise ValueError('No compatible DDS wheels supplied')
    payload['_native/index.json'] = (json.dumps(catalog, indent=2, sort_keys=True) + '\n').encode()
    return payload, catalog

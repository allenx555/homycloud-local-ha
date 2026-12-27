"""Offline inventory preflight. No native libraries, network or private output."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from custom_components.homycloud_local.inventory import InventoryError
from custom_components.homycloud_local.runtime import load_runtime
from custom_components.homycloud_local.profiles import profile_coverage


def summary(path):
    devices = load_runtime(path)['devices']
    counts = Counter(spec['component'] for device in devices for spec in device['entities'].values())
    return {'valid': True, 'devices': len(devices), 'entities': sum(counts.values()),
            'platforms': dict(sorted(counts.items()))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inventory', required=True, type=Path)
    parser.add_argument('--profiles', action='store_true', help='Include anonymous profile coverage')
    args = parser.parse_args()
    try:
        result = summary(args.inventory)
        if args.profiles:
            result['profile_coverage'] = profile_coverage(load_runtime(args.inventory))
    except InventoryError as err:
        result = {'valid': False, 'field': str(err)}
    except (OSError, UnicodeError, ValueError):
        result = {'valid': False, 'field': 'file'}
    print(json.dumps(result))
    return 0 if result['valid'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

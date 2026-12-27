"""Build a private inventory from the resident's own data. No network or overwrite."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from custom_components.homycloud_local.inventory import InventoryError, parse_json
from custom_components.homycloud_local.profiles import generate_inventory
from custom_components.homycloud_local.runtime import save_new


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        config = generate_inventory(parse_json(args.source.read_text(encoding='utf-8-sig')))
        save_new(args.output, config)
    except InventoryError as exc:
        parser.error('Invalid field: ' + str(exc))
    except FileExistsError:
        parser.error('Output exists, choose a new path')
    except (OSError, UnicodeError, ValueError):
        parser.error('Cannot read source or create output')
    print(json.dumps({'created':True, 'devices':len(config['devices']), 'network_used':False}))


if __name__ == '__main__':
    main()

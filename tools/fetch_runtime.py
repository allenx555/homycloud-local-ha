"""Fetch or verify the exact runtime artifacts tested with this integration."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.prepare_build_inputs import cached_input
from tools.runtime_install_plan import inspect_wheel


def prepare(directory, *, arch=None, offline=False):
    root = Path(__file__).resolve().parents[1]
    catalog = json.loads((root/'packaging/runtime-wheels.json').read_text(encoding='utf-8'))
    selected = [item for item in catalog['wheels'] if not arch or item['tag'].endswith('_'+arch)]
    if not selected or len({i['tag'] for i in selected}) != len(selected):
        raise ValueError('Missing or ambiguous platform')
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for item in selected:
        path = cached_input(dict(item,url=item['download_url']),directory,offline=offline)
        result = inspect_wheel(path, item['sha256'], {item['tag']})
        print(json.dumps(result))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--arch',choices=('x86_64','aarch64'))
    parser.add_argument('--offline',action='store_true')
    args = parser.parse_args()
    prepare(args.output, arch=args.arch, offline=args.offline)

"""Download the locked DDS sources and pure-Python build tooling for a native runner."""
import argparse
import json
from pathlib import Path
import shutil

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.prepare_build_inputs import cached_input

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    'cyclonedds-source.tar.gz', 'cyclonedds-python-source.tar.gz',
    'cyclonedds-python-pr323.patch', 'cyclonedds-python-pr327.patch',
}


def prepare(target):
    lock = json.loads((ROOT/'packaging/inputs.lock.json').read_text(encoding='utf-8'))
    target.mkdir(parents=True, exist_ok=False)
    inputs = target/'inputs'
    wheels = target/'wheelhouse'
    inputs.mkdir()
    wheels.mkdir()
    for item in lock['inputs']:
        if item['filename'] in SOURCES:
            cached_input(item, inputs)
    if {p.name for p in inputs.iterdir()} != SOURCES:
        raise ValueError('Incomplete source lock')
    for item in lock['wheels']:
        if not item['filename'].endswith(('-py3-none-any.whl', '-py2.py3-none-any.whl')):
            raise ValueError('Non-portable build tool')
        cached_input(item, wheels)
    for name in ('prepare_python.py', 'build_native.sh', 'Dockerfile.native'):
        shutil.copyfile(ROOT/'packaging'/name, target/name)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path)
    prepare(parser.parse_args().target)

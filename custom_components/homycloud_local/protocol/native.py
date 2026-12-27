"""Select the bundled DDS binding on a worker thread. No downloads or pip writes."""
import hashlib
from importlib import import_module, metadata
import json
from pathlib import Path
import sys
import threading

VERSION = '11.0.1+homycloud.2'
NATIVE_DIR = Path(__file__).resolve().parents[1] / '_native'
_LOCK = threading.Lock()
_loaded = None


class NativeError(RuntimeError):
    """A permanent installation problem with a translation key."""


def select_runtime(directory, compatible):
    index = directory / 'index.json'
    if not index.is_file():
        return None
    catalog = json.loads(index.read_text(encoding='utf-8'))
    if catalog['version'] != VERSION:
        raise NativeError('runtime_corrupt')
    for tag in compatible:
        if tag not in catalog['targets']:
            continue
        target = directory / tag
        files = catalog['targets'][tag]['files']
        if ('cyclonedds/__init__.py' not in files
                or not any(p.startswith('cyclonedds.libs/libddsc') for p in files)):
            raise NativeError('runtime_corrupt')
        for name, digest in files.items():
            path = target / name
            if (not path.resolve().is_relative_to(target.resolve()) or not path.is_file()
                    or hashlib.sha256(path.read_bytes()).hexdigest() != digest):
                raise NativeError('runtime_corrupt')
        return target
    raise NativeError('runtime_incompatible')


def ensure_native():
    """Do not switch native versions or reload shared objects in a live HA process."""
    global _loaded
    with _LOCK:
        if _loaded is not None:
            return _loaded
        try:
            from packaging.tags import sys_tags
            target = select_runtime(NATIVE_DIR, (str(tag) for tag in sys_tags()))
            if 'cyclonedds' in sys.modules or target is None:
                try:
                    version = metadata.version('cyclonedds')
                except metadata.PackageNotFoundError:
                    raise NativeError('runtime_missing') from None
                if version != VERSION:
                    raise NativeError('runtime_conflict')
                import_module('cyclonedds')
                _loaded = 'installed'
            else:
                # Python's standard import lock protects the extension. Its package
                # __path__ suffices for lazy submodule imports after this point.
                root = str(target)
                sys.path.insert(0, root)
                try:
                    module = import_module('cyclonedds')
                    if not Path(module.__file__).resolve().is_relative_to(target.resolve()):
                        raise NativeError('runtime_conflict')
                finally:
                    sys.path.remove(root)
                _loaded = target.name
        except NativeError:
            raise
        except (ImportError, OSError, ValueError, IndexError, KeyError, TypeError, RuntimeError):
            raise NativeError('runtime_corrupt') from None
        return _loaded


def runtime_info():
    return {'version': VERSION, 'source': _loaded or 'not_loaded'}

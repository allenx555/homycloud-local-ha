import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from custom_components.homycloud_local.protocol.native import NativeError, select_runtime
from tools.build_release import build_release
from tools.bundle_runtime import bundle_runtime
from tests import test_runtime_wheel


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.directory = Path(self.scratch.name)
        self.wheels = self.directory/'wheels'
        self.wheels.mkdir()
        self.tags = ['cp314-cp314-musllinux_1_2_' + a for a in ('aarch64', 'x86_64')]
        for arch, tag in enumerate(self.tags):
            wheel, _ = test_runtime_wheel.WheelTests().wheel(self.wheels, tag=tag)
            with zipfile.ZipFile(wheel, 'a') as archive:
                archive.writestr('cyclonedds/__init__.py', b'')
                archive.writestr('cyclonedds/_clayer.fixture.so', str(arch).encode())
            wheel.rename(self.wheels / f'{arch}.whl')

    def test_release_targets_are_isolated_checked_and_selectable(self):
        output = self.directory/'dist'
        meta = build_release(Path(__file__).resolve().parents[1], output, wheel_dir=self.wheels)
        self.assertTrue(meta['native_runtime_bundled'])
        self.assertEqual(set(meta['native_targets']), set(self.tags))
        with zipfile.ZipFile(output/'homycloud_local.zip') as z:
            z.extractall(self.directory/'component')
        root = self.directory/'component'/'_native'
        for i, tag in enumerate(self.tags):
            chosen = select_runtime(root, ['unsupported', tag])
            self.assertEqual((chosen/'cyclonedds/_clayer.fixture.so').read_bytes(), str(i).encode())
            self.assertIn(tag, json.loads((root/'index.json').read_text())['targets'])
        with self.assertRaisesRegex(NativeError,'runtime_incompatible'):
            select_runtime(root, ['cp313'])
        (chosen/'cyclonedds/__init__.py').write_text('changed')
        with self.assertRaisesRegex(NativeError,'runtime_corrupt'):
            select_runtime(root, [self.tags[-1]])
        for line in (output/'SHA256SUMS').read_text().splitlines():
            digest, name = line.split('  ')
            self.assertEqual(hashlib.sha256((output/name).read_bytes()).hexdigest(),digest)

    def test_duplicate_platform_and_extra_payload_rejected(self):
        duplicate = self.wheels/'duplicate.whl'
        duplicate.write_bytes((self.wheels/'0.whl').read_bytes())
        with self.assertRaisesRegex(ValueError, 'Duplicate DDS platform'):
            bundle_runtime(self.wheels)
        with zipfile.ZipFile(self.wheels/'0.whl','a') as archive:
            archive.writestr('unlisted/secret.json','no')
        with self.assertRaisesRegex(ValueError,'Unexpected DDS wheel member'):
            bundle_runtime(self.wheels)

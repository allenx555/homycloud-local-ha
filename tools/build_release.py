"""Build a versioned integration ZIP from public source files, optionally including native CI wheels."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile

from packaging.version import Version

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.build_candidate import read_source
from tools.bundle_runtime import bundle_runtime

DOMAIN = 'homycloud_local'
TAG_PATTERN = re.compile(
    r'v(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)'
    r'(?:-?(?:alpha|beta|rc|dev|a|b)[.-]?\d*)?'
)


def release_version(tag, source_version):
    if tag:
        if not TAG_PATTERN.fullmatch(tag):
            raise ValueError('Expected a version tag such as v1.2.3 or v1.2.3-rc.1')
        version = Version(tag[1:])
    else:
        version = Version(source_version)
    return str(version), version.is_prerelease


def digest(data):
    return hashlib.sha256(data).hexdigest()


def validate_release_source(root, tag):
    """A tag must not promote a candidate while its source still declares an RC."""
    import tomllib
    manifest = Path(root) / 'custom_components' / DOMAIN / 'manifest.json'
    source = json.loads(manifest.read_text(encoding='utf-8'))['version']
    project = tomllib.loads((Path(root) / 'pyproject.toml').read_text(encoding='utf-8'))
    version, _ = release_version(tag, source)
    if source != version or project['project']['version'] != version:
        raise ValueError('Tag, integration manifest and pyproject version must agree')


def build_release(root, output, *, tag=None, commit=None, wheel_dir=None):
    root, output = Path(root), Path(output)
    if output.exists():
        raise FileExistsError('Release output already exists; choose a new directory')
    if commit is not None and not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('Source commit must be a full SHA-1 commit ID')
    component = root / 'custom_components' / DOMAIN
    paths = set()
    for pattern in ('*.py', 'protocol/*.py', 'manifest.json', 'strings.json',
                    'protocol/schemas.json', 'translations/*.json', 'brand/*.png'):
        paths.update(component.glob(pattern))
    files = {path.relative_to(component).as_posix(): read_source(root, path.relative_to(root))
             for path in sorted(paths)}
    required = {'__init__.py', 'manifest.json', 'config_flow.py',
                'strings.json', 'protocol/schemas.json', 'brand/icon.png'}
    if required - files.keys():
        raise ValueError('Integration source is incomplete')
    manifest = json.loads(files['manifest.json'])
    if manifest['domain'] != DOMAIN:
        raise ValueError('Unexpected integration domain')
    version, prerelease = release_version(tag, manifest['version'])
    manifest['version'] = version
    files['manifest.json'] = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode()
    targets = {}
    if wheel_dir is not None:
        native, catalog = bundle_runtime(wheel_dir)
        files.update(native)
        targets = {target: {k: v for k, v in item.items() if k != 'files'}
                   for target, item in catalog['targets'].items()}
    # All inputs are validated before creating output; existing artifacts are never overwritten.
    output.mkdir(parents=True)
    archive_path = output / f'{DOMAIN}.zip'
    with zipfile.ZipFile(archive_path, 'x') as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    archive_hash = digest(archive_path.read_bytes())
    metadata = {
        'domain': DOMAIN, 'version': version, 'tag': tag, 'source_commit': commit,
        'prerelease': prerelease, 'native_runtime_bundled': bool(targets),
        'native_targets': targets,
        'archive': {'filename': archive_path.name, 'sha256': archive_hash,
                    'size_bytes': archive_path.stat().st_size},
        'files': {name: {'sha256': digest(data), 'size_bytes': len(data)}
                  for name, data in sorted(files.items())},
    }
    metadata_path = output / 'release-manifest.json'
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + '\n',
                             encoding='utf-8', newline='\n')
    checksums = (
        f'{archive_hash}  {archive_path.name}\n'
        f'{digest(metadata_path.read_bytes())}  {metadata_path.name}\n')
    for item in targets.values():
        name = item['wheel']
        data = (Path(wheel_dir) / name).read_bytes()
        if digest(data) != item['sha256']:
            raise ValueError('Wheel changed during packaging')
        (output / name).write_bytes(data)
        checksums += f"{item['sha256']}  {name}\n"
    (output / 'SHA256SUMS').write_text(checksums, encoding='utf-8', newline='\n')
    runtime_note = ('内含 CycloneDDS 运行时，支持 ' + '、'.join(sorted(targets)) +
                    '。无需另装 wheel，首次配置请先完成本户只读查询。' if targets else
                    '此源码测试包未包含运行时，需要另行准备与 HA 环境匹配的 CycloneDDS。')
    candidate = ''
    if prerelease and Version(version).release == (1, 0, 0):
        candidate = (
            '**预发布版，第二户实机验收尚未完成。** 常规安装使用 '
            '[v0.5.0](https://github.com/allenx555/homycloud-local-ha/releases/tag/v0.5.0)。\n\n'
            '本版增加通道反馈核对、窗帘方向确认、清单变更预览、只读检查工具及可选 Zigbee 回读。'
            '升级前先关闭控制，核对本户分区和设备 ID。启用窗帘控制须重新确认实际方向。'
            'Zigbee 回读默认关闭。现场试点请按'
            f'[第二户验收清单](https://github.com/allenx555/homycloud-local-ha/blob/{tag or "main"}/docs/PILOT.md)执行。\n\n'
        )
    notes = (
        f'HomyCloud {version}\n\n'
        f'{candidate}'
        '下载 `homycloud_local.zip`，将包内文件解压到 HA 配置目录的 '
        '`custom_components/homycloud_local/`，然后重启 HA。请先备份已有配置。\n\n'
        '升级前请按对应版本 README 离线预检清单，窗帘方向须为布尔值。此 ZIP 不含私有清单。'
        '从 0.4.x 或更早版本升级后，请核对设备并逐个勾选需要授权的实体。'
        f'{runtime_note}\n\n'
        '`SHA256SUMS` 用于校验下载文件，`release-manifest.json` 记录版本、源码提交及包内文件摘要。\n'
    )
    (output / 'RELEASE_NOTES.md').write_text(notes, encoding='utf-8', newline='\n')
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--output', type=Path, default=Path('dist'))
    parser.add_argument('--tag')
    parser.add_argument('--commit')
    parser.add_argument('--wheel-dir', type=Path)
    parser.add_argument('--github-output', type=Path)
    args = parser.parse_args()
    if args.github_output:
        validate_release_source(args.root, args.tag)
    metadata = build_release(args.root, args.output, tag=args.tag, commit=args.commit,
                             wheel_dir=args.wheel_dir)
    if args.github_output:
        with args.github_output.open('a', encoding='utf-8', newline='\n') as stream:
            stream.write(f"version={metadata['version']}\n")
            stream.write(f"prerelease={str(metadata['prerelease']).lower()}\n")
    print(json.dumps({key: metadata[key] for key in
                     ('version', 'prerelease', 'native_runtime_bundled', 'archive')}, indent=2))


if __name__ == '__main__':
    main()

"""Disposable HA upgrade and rollback drill for signed-off release ZIP hashes.

No production path arguments. The parent generates fresh temporary homes and
starts a clean Python process per build. DDS is always simulated in this drill.
"""
import asyncio
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch
from zipfile import ZipFile

DOMAIN = 'homycloud_local'
ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reference(registry, entry):
    return sorted([item.unique_id, item.entity_id, item.name, item.area_id, item.device_id]
                  for item in registry.entities.values() if item.config_entry_id == entry.entry_id)


async def stage(root, first):
    # This process only runs inside a new, isolated CI container. It never takes
    # a user's config directory, runs automations or imports the native library.
    if root.parent != Path(tempfile.gettempdir()) or not root.name.startswith('homycloud-drill-'):
        raise ValueError('Expected a temporary drill directory')
    if not (root/'.synthetic').is_file():
        raise ValueError('Missing test marker')
    sys.path.insert(0, str(root))
    sys.modules['awscrt'] = None
    from homeassistant import loader
    from homeassistant.bootstrap import async_load_base_functionality
    from homeassistant.config_entries import ConfigEntries, ConfigEntryState, SOURCE_USER
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import area_registry as ar, entity_registry as er
    from custom_components.homycloud_local import coordinator
    from custom_components.homycloud_local.protocol.state import StateStore

    installed = root/'custom_components'/DOMAIN
    assert Path(coordinator.__file__).resolve().parent == installed.resolve()
    version = json.loads((installed/'manifest.json').read_text())['version']
    inventory = root/'homycloud_local/inventory.json'
    data = json.loads(inventory.read_text(encoding='utf-8'))
    expected = sum(len(device['entities']) for device in data['devices'])

    class Offline:
        def __init__(self, **kwargs):
            assert kwargs['read_only'] is True
            self.store = StateStore()
            self.devices = kwargs['devices']
            self.matched = {}
            self.changed = True

        def start(self):
            for device in self.devices:
                for key in device.get('query_keys', device['entities']):
                    value = {'mode':'cold', 'level':'low', 'control':'stop', 'fan_speed_enum':'low'}.get(
                        key, 'false' if key.startswith('switch') else '21' if 'temp' in key else '1')
                    self.store.update(device['id'], key, value, 1)

        def poll(self):
            previous, self.changed = self.changed, False
            return previous

        def request(self, did):
            self.matched[did] = set(self.store.values[did])

        def command(self, *args):
            raise AssertionError('Unexpected control')

        def close(self):
            pass

    hass = HomeAssistant(str(root))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    hass.config_entries = ConfigEntries(hass, {'http':{'server_host':'127.0.0.1','server_port':18124}})
    assert await async_load_base_functionality(hass)
    manager = hass.config_entries
    registry = er.async_get(hass)
    entry = None
    try:
        with patch.object(coordinator, 'DdsClient', Offline):
            if first:
                flow = await manager.flow.async_init(DOMAIN,context={'source':SOURCE_USER})
                result = await manager.flow.async_configure(flow['flow_id'],{
                    'inventory_path':'homycloud_local/inventory.json','enable_control':False})
                assert result['type']=='create_entry'
                entry = result['result']
            else:
                entry, = manager.async_entries(DOMAIN)
                assert await manager.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            assert entry.state == ConfigEntryState.LOADED and entry.runtime_data.read_only
            for _ in range(50):
                if len(entry.runtime_data.data['online']) == len(data['devices']):
                    break
                await asyncio.sleep(.05)
            assert len(entry.runtime_data.data['online']) == len(data['devices'])
            assert len(reference(registry,entry)) == expected
            if first:
                area = ar.async_get(hass).async_get_or_create('Synthetic room')
                entity_id = reference(registry,entry)[0][1]
                registry.async_update_entity(entity_id, new_entity_id=entity_id.split('.')[0]+'.test_alias',
                                             name='Resident label',area_id=area.id)
                await hass.async_block_till_done()
            current = {'inventory':digest(inventory),'entry':entry.entry_id,'items':reference(registry,entry)}
            if first:
                assert any(item[1].endswith('.test_alias') and item[2]=='Resident label'
                           and item[3] for item in current['items'])
                (root/'baseline.json').write_text(json.dumps(current))
            else:
                assert current == json.loads((root/'baseline.json').read_text()), 'Registry or inventory changed'
            assert all(hass.states.get(values[1]) is not None for values in current['items'])
            print(json.dumps({'version':version,'entities':expected,'read_only':True,
                              'registry_and_inventory_match':True}),flush=True)
    finally:
        if entry is not None and entry.state == ConfigEntryState.LOADED:
            assert await manager.async_unload(entry.entry_id)
        await hass.async_stop(force=True)


def drill():
    """Use historical released archives plus the exact RC output of this workflow."""
    versions = json.loads((ROOT/'packaging/upgrade-fixtures.json').read_text())
    releases = {version:ROOT/'dist'/f'{version}.zip' for version in versions}
    for version, path in releases.items():
        assert digest(path) == versions[version]
    releases['candidate'] = ROOT/'dist/homycloud_local.zip'
    assert digest(releases['candidate']) == json.loads(
        (ROOT/'dist/release-manifest.json').read_text())['archive']['sha256']
    sequence = [*versions,'candidate',list(versions)[-1],'candidate']
    for fixture in ('panel','sensor'):
        with tempfile.TemporaryDirectory(prefix='homycloud-drill-') as dirname:
            root=Path(dirname)
            (root/'.synthetic').touch()
            (root/'homycloud_local').mkdir()
            shutil.copyfile(ROOT/'tests/fixtures'/f'{fixture}.json',root/'homycloud_local/inventory.json')
            component=root/'custom_components'/DOMAIN
            for index, name in enumerate(sequence):
                if component.exists():
                    component.rename(root/f'previous-{index}')
                with ZipFile(releases[name]) as z:
                    assert not z.testzip()
                    z.extractall(component)
                subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),'stage',str(root),str(index)],
                               cwd=root,check=True,timeout=65)
            print(json.dumps({'fixture':fixture,'upgrade_and_rollback':sequence,'passed':True}),flush=True)


if __name__ == '__main__':
    if len(sys.argv) == 1:
        drill()
    elif len(sys.argv) == 4 and sys.argv[1] == 'stage':
        asyncio.run(stage(Path(sys.argv[2]).resolve(),sys.argv[3]=='0'))
    else:
        raise SystemExit('Run without arguments in the isolated CI container')

"""Exercise the exact unpacked release with HA and native DDS on loopback.

Run as a standalone process inside the disposable, network-disabled HA container.
This script accepts no paths, credentials or network parameters.
"""
import asyncio
from importlib import metadata
import json
from pathlib import Path
import platform
import shutil
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


async def run(root):
    from homeassistant import loader
    from homeassistant.bootstrap import async_load_base_functionality
    from homeassistant.config_entries import ConfigEntries, ConfigEntryState, SOURCE_USER
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import entity_registry as er
    from custom_components.homycloud_local import coordinator
    from custom_components.homycloud_local.protocol import probe
    from custom_components.homycloud_local.protocol.native import runtime_info
    from verify_packaged_runtime import LocalPeer, XML

    domain = 'homycloud_local'
    install = root / 'custom_components' / domain
    assert Path(coordinator.__file__).resolve().parent == install
    manifest = json.loads((install / 'manifest.json').read_text())
    for requirement in manifest['requirements']:
        name, version = requirement.split('==')
        assert metadata.version(name) == version, 'Unexpected HA dependency version'
    inventory = {
        'partition': 'fixture-packaged-ha',
        'dds_xml': XML,
        'devices': [{'id': 'panel', 'name': 'Fixture', 'entities': {
            'switch_1': {'component': 'switch', 'name': 'Button'},
        }}],
    }
    (root / 'inventory.json').write_text(json.dumps(inventory))
    hass = HomeAssistant(str(root))
    loader.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {'http': {'server_host':'127.0.0.1','server_port':18124}})
    assert await async_load_base_functionality(hass)
    manager = hass.config_entries
    registry = er.async_get(hass)
    entry = None
    try:
        # All client operations still use the packaged CycloneDDS library, including
        # discovery, request writes, serialization, filtering and response reads.
        with patch.object(probe, 'DdsClient', LocalPeer), patch.object(coordinator, 'DdsClient', LocalPeer):
            form = await manager.flow.async_init(domain, context={'source': SOURCE_USER})
            preview = await manager.flow.async_configure(form['flow_id'], {
                'inventory_path': 'inventory.json', 'create_inventory': False})
            assert preview.get('step_id') == 'confirm', preview.get('errors')
            counts = preview['description_placeholders']
            assert counts['matched'] == '1' and counts['missing'] == '0'
            result = await manager.flow.async_configure(preview['flow_id'], {'start_over': False})
            entry = result['result']
            for attempt in range(2):
                await hass.async_block_till_done()
                assert entry.state == ConfigEntryState.LOADED and entry.runtime_data.read_only
                for _ in range(150):
                    if entry.runtime_data.data.get('matched') == ['panel']:
                        break
                    await asyncio.sleep(.1)
                assert entry.runtime_data.data.get('matched') == ['panel']
                entity, = [item for item in registry.entities.values() if item.config_entry_id == entry.entry_id]
                assert hass.states.get(entity.entity_id).state == 'off'
                if not attempt:
                    original = entity.entity_id
                    assert await manager.async_reload(entry.entry_id)
                else:
                    assert entity.entity_id == original
            assert runtime_info()['source'].endswith('_' + platform.machine())
            assert await manager.async_unload(entry.entry_id)
            print(json.dumps({'packaged_ha': manifest['version'], 'arch': platform.machine(),
                              'matched': 1, 'read_only': True, 'reloaded': True,
                              'unloaded': True, 'control_writer': False}), flush=True)
    finally:
        if entry is not None and entry.state == ConfigEntryState.LOADED:
            await manager.async_unload(entry.entry_id)
        await hass.async_stop(force=True)


if __name__ == '__main__':
    with TemporaryDirectory(prefix='ha-packaged-') as dirname:
        root = Path(dirname).resolve()
        shutil.copytree(Path(__file__).resolve().parent / 'custom_components', root / 'custom_components')
        sys.path.insert(0, str(root))
        asyncio.run(run(root))

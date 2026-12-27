"""Load/reload/unload a real HA config entry with simulated DDS, in a disposable config."""
import argparse
import asyncio
from collections import Counter
from contextlib import nullcontext
import json
import logging
from pathlib import Path
import shutil
import sys
from types import MappingProxyType
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
# This fixture configures no cloud services. Use botocore's optional-CRT fallback
# to isolate the local integration from the independently reproduced native SDK abort.
sys.modules['awscrt']=None
from homeassistant.core import HomeAssistant
from homeassistant import loader
from homeassistant.config_entries import ConfigEntries, ConfigEntry, ConfigEntryState, SOURCE_USER, SOURCE_RECONFIGURE
from homeassistant.helpers import entity_registry as er, device_registry as dr
from homeassistant.exceptions import HomeAssistantError
from custom_components.homycloud_local.protocol.state import StateStore
from custom_components.homycloud_local.protocol.client import DdsClient
from custom_components.homycloud_local.runtime import load_runtime
from custom_components.homycloud_local.protocol.probe import ProbeError
from custom_components.homycloud_local.diagnostics import async_get_config_entry_diagnostics
from custom_components.homycloud_local.permissions import controls
from custom_components.homycloud_local.schedule_links import async_setup_schedule_links


class FakeDds:
    writes=0
    def __init__(self,**kwargs):
        self.devices=kwargs['devices'];self.store=StateStore();self.changed=True
        self.read_only=kwargs['read_only']; self.change=None; self.matched={}
    def start(self):
        for device in self.devices:
            for key in device.get('query_keys',list(device['entities'])):
                value=('false' if key.startswith('switch') else '21.0' if 'temp' in key else
                       '50' if key=='percent_control' else 'stop' if key=='control' else
                       'middle' if key=='level' else 'low' if key=='fan_speed_enum' else
                       'cold' if key=='mode' else 'air_conditioner' if key=='work_mode' else 'unknown')
                self.store.update(device['id'],key,value,1)
    def poll(self):
        result=self.changed;self.changed=False;return result
    def request(self,did):
        self.matched[did]=set(self.store.values[did])
    def command(self,*args):
        type(self).writes+=1;raise AssertionError('Read-only probe attempted device control')
    def close(self):pass


class ReadOnlyDds(DdsClient):
    writers_created=0
    command_attempts=0
    def start(self):
        if not self.read_only:raise AssertionError('Real DDS must remain read-only')
        super().start()
        if self.change is not None:
            type(self).writers_created+=1
            raise AssertionError('Control writer created during read-only probe')
    def command(self,*args):
        type(self).command_attempts+=1
        raise AssertionError('Real DDS control blocked by the probe')


async def wait_online(entry,expected):
    for _ in range(100):
        if len(entry.runtime_data.data['online'])==expected:return
        await asyncio.sleep(.2)
    raise AssertionError('Not all configured devices responded')


async def reconfigure_probe(hass, entry, config, registry, expected_devices):
    """Exercise both recovery and successful IP changes using simulated DDS only."""
    start_ids={e.entity_id for e in registry.entities.values() if e.config_entry_id==entry.entry_id}
    original=(config/'inventory.json').read_bytes()
    helper=registry.async_get_or_create('input_datetime','input_datetime','fixture-start',
                                        suggested_object_id='fixture_start')
    helper_id=helper.entity_id
    registry.async_update_entity(helper_id, name='Resident timer name')
    async_setup_schedule_links(hass, entry, {helper_id:'simulated-0'})
    await hass.async_block_till_done()
    device=dr.async_get(hass).async_get_device_by_identifier(('homycloud_local','simulated-0'),entry.entry_id)
    assert registry.async_get(helper_id).device_id == device.id
    assert registry.async_get(helper_id).entity_category == 'config'
    flow=hass.config_entries.flow
    step=await flow.async_init('homycloud_local',context={
        'source':SOURCE_RECONFIGURE,'entry_id':entry.entry_id})
    assert step['step_id']=='reconfigure'
    confirm=await flow.async_configure(step['flow_id'],{
        'inventory_path':'inventory.json','gateway':'192.168.222.11'})
    assert confirm['step_id']=='apply'
    with patch('custom_components.homycloud_local.config_flow.probe_inventory',
               side_effect=ProbeError('cannot_connect')):
        failed=await flow.async_configure(confirm['flow_id'],{'start_over':False})
    assert failed['errors']=={'base':'cannot_connect'}, failed.get('errors')
    assert entry.state==ConfigEntryState.LOADED and entry.data['inventory_path']=='inventory.json'
    original_helper=registry.async_get(helper_id)
    assert original_helper.device_id is None and original_helper.entity_category is None
    assert original_helper.name == 'Resident timer name'
    await wait_online(entry,expected_devices)
    result=await flow.async_configure(failed['flow_id'],{'start_over':False})
    assert result['type']=='abort' and result['reason']=='reconfigure_successful'
    await hass.async_block_till_done()
    await wait_online(entry,expected_devices)
    assert entry.state==ConfigEntryState.LOADED and entry.runtime_data.read_only
    assert entry.data['inventory_path']!='inventory.json'
    assert (config/'inventory.json').read_bytes()==original
    assert '192.168.222.11' in entry.runtime_data.config['dds_xml']
    assert not entry.options.get('enable_control')
    assert start_ids=={e.entity_id for e in registry.entities.values() if e.config_entry_id==entry.entry_id}
    print(json.dumps({'reconfigure':True,'failed_probe_recovered':True,'preserved_entity_ids':True,
                      'schedule_helper_detached':True}))


async def permission_probe(hass, entry, options, expected_devices):
    """Grant exactly one channel, using a fake transport which rejects all writes."""
    manager=hass.config_entries.options
    choices=controls(entry.runtime_data.config)
    key=next(k for k,v in choices.items() if v.entity=='switch_1')
    denied=await manager.async_configure(options['flow_id'],{
        'enable_control':True,'allowed_controls':[]})
    assert denied['errors']=={'base':'select_controls'}
    cover=next(k for k,v in choices.items() if v.platform=='cover')
    denied=await manager.async_configure(denied['flow_id'],{
        'enable_control':True,'allowed_controls':[cover]})
    assert denied['errors']=={'base':'confirm_cover_direction'}
    for _ in range(100):
        if len(entry.runtime_data.data.get('matched', [])) == expected_devices:
            break
        await asyncio.sleep(.1)
    assert len(entry.runtime_data.data.get('matched', [])) == expected_devices
    accepted=await manager.async_configure(denied['flow_id'],{
        'enable_control':True,'allowed_controls':[key]})
    assert accepted['type']=='create_entry'
    await hass.async_block_till_done()
    await wait_online(entry,expected_devices)
    assert not entry.runtime_data.read_only
    assert entry.runtime_data.grants=={('simulated-0','switch_1','switch_1')}
    summary=await async_get_config_entry_diagnostics(hass,entry)
    assert summary['authorized_entities']==1 and 'simulated-0' not in json.dumps(summary)
    print(json.dumps({'scoped_permission':True,'redacted_diagnostics':True,
                      'unconfirmed_cover_denied':True}))


async def main(config,inventory,real_dds=False,wizard=False):
    if real_dds and wizard:
        raise ValueError('The wizard test uses synthetic devices only')
    errors=[]
    class ErrorCapture(logging.Handler):
        def emit(self,record):
            if record.levelno>=logging.ERROR:errors.append(record.name)
    handler=ErrorCapture()
    for logger in ['homeassistant.helpers.entity','homeassistant.helpers.entity_platform','homeassistant.helpers.update_coordinator']:
        logging.getLogger(logger).addHandler(handler)
    config.mkdir(parents=True,exist_ok=False)
    source=Path(__file__).resolve().parents[1]/'custom_components'
    shutil.copytree(source,config/'custom_components',ignore=shutil.ignore_patterns('__pycache__'))
    if not wizard:
        shutil.copyfile(inventory,config/'inventory.json')
    hass=HomeAssistant(str(config));loader.async_setup(hass)
    hass.config.skip_pip=True
    hass.config_entries=ConfigEntries(hass,{'http':{'server_host':'127.0.0.1','server_port':18124}})
    from homeassistant.bootstrap import async_load_base_functionality
    assert await async_load_base_functionality(hass)
    try:
        client_type = ReadOnlyDds if real_dds else FakeDds
        with patch('custom_components.homycloud_local.coordinator.DdsClient', client_type), \
                patch('custom_components.homycloud_local.protocol.probe.DdsClient', client_type):
            form=await hass.config_entries.flow.async_init('homycloud_local',context={'source':SOURCE_USER})
            assert form['type']=='form'
            preview=await hass.config_entries.flow.async_configure(form['flow_id'],{
                'inventory_path':'inventory.json','create_inventory':wizard})
            if wizard:
                assert preview['step_id']=='gateway'
                device_step=await hass.config_entries.flow.async_configure(preview['flow_id'],{
                    'gateway':'192.168.222.10','partition':'synthetic-home'})
                assert device_step['step_id']=='device'
                for i, profile in enumerate(('panel_1','cover','ac_full')):
                    preview=await hass.config_entries.flow.async_configure(device_step['flow_id'],{
                        'id':f'simulated-{i}','name':f'Panel {i}','profile':profile,
                        'invert_position':False,'add_another':i<2})
                inventory=config/'inventory.json'
                assert not inventory.exists()
            assert preview['step_id']=='confirm', preview.get('errors')
            created=await hass.config_entries.flow.async_configure(preview['flow_id'],{'start_over':False})
            assert created['type']=='create_entry',created['type']
            entry=created['result']
            assert entry.title=='HomyCloud'
            assert entry.data['enable_control'] is False
            duplicate=await hass.config_entries.flow.async_init('homycloud_local',context={'source':SOURCE_USER})
            assert duplicate['type']=='abort'
            options=await hass.config_entries.options.async_init(entry.entry_id)
            assert options['type']=='form' 
            devices=load_runtime(inventory)['devices']
            expected_devices=len(devices)
            expected=Counter(spec['component'] for d in devices for spec in d['entities'].values())
            await wait_online(entry,expected_devices)
            await asyncio.sleep(.2)
            assert entry.state==ConfigEntryState.LOADED,entry.state
            registry=er.async_get(hass)
            registered=[e for e in registry.entities.values() if e.config_entry_id==entry.entry_id]
            counts=dict(Counter(e.domain for e in registered))
            assert counts==expected,counts
            invalid=[]
            for registered_entity in registered:
                obj=hass.data[registered_entity.domain].get_entity(registered_entity.entity_id)
                raw=obj.state
                if raw is not None and not isinstance(raw,(str,int,float,bool)):
                    invalid.append({'platform':registered_entity.domain,'class':type(obj).__name__,
                                    'state_type':type(raw).__name__,'bound_to_self':getattr(raw,'__self__',None) is obj})
            print(json.dumps({'invalid_states':invalid}),flush=True)
            assert not invalid,'Entity returned a non-scalar state'
            assert all(hass.states.get(item.entity_id) is not None for item in registered)
            switch=next((e.entity_id for e in registered if e.domain=='switch'),None)
            if switch:
                try:
                    await hass.services.async_call('switch','turn_on',{'entity_id':switch},blocking=True)
                except HomeAssistantError:
                    pass
                else:
                    raise AssertionError('Read-only HA service was not rejected')
            summary=await async_get_config_entry_diagnostics(hass,entry)
            assert summary['devices']==expected_devices and summary['read_only']
            assert 'inventory_path' not in json.dumps(summary)
            if wizard:
                await permission_probe(hass,entry,options,expected_devices)
                await reconfigure_probe(hass,entry,config,registry,expected_devices)
            old=entry.runtime_data
            assert await hass.config_entries.async_reload(entry.entry_id)
            await wait_online(entry,expected_devices)
            await asyncio.sleep(.2)
            assert old._worker.done()
            assert {e.entity_id for e in registry.entities.values() if e.config_entry_id==entry.entry_id} == {
                e.entity_id for e in registered}
            active=entry.runtime_data
            assert await hass.config_entries.async_unload(entry.entry_id)
            assert active._worker.done()
            assert FakeDds.writes==0
            assert not errors,errors
            print(json.dumps({'config_entry_loaded':True,'config_flow_passed':True,'duplicate_rejected':True,'options_form_passed':True,'registered_entities':len(registered),'platforms':counts,
                              'reload_passed':True,'unload_passed':True,'readonly_service_rejected':True if switch else None,
                              'simulated_dds_writes':FakeDds.writes,'background_errors':len(errors),'optional_aws_crt_disabled_in_fixture':True,'real_dds':real_dds,'native_control_writers_created':ReadOnlyDds.writers_created,'real_control_attempts':ReadOnlyDds.command_attempts}),flush=True)
    finally:
        await hass.async_stop()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--inventory',type=Path)
    parser.add_argument('--wizard',action='store_true',help='Exercise new inventory creation with simulated devices')
    parser.add_argument('--real-dds',action='store_true',help='Only enables real read-only queries; control remains blocked')
    args=parser.parse_args()
    if not args.inventory and not args.wizard:
        parser.error('--inventory or --wizard required')
    asyncio.run(main(args.config,args.inventory,args.real_dds,args.wizard))

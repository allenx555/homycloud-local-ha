"""Run under HA's Python environment; uses simulated DDS, never a gateway."""
import asyncio
import importlib.util
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
from custom_components.homycloud_local.protocol.state import StateStore, validate_command
from custom_components.homycloud_local.runtime import fingerprint
from custom_components.homycloud_local.permissions import controls

HA_AVAILABLE = importlib.util.find_spec('homeassistant') is not None
if HA_AVAILABLE:
    from homeassistant.core import HomeAssistant
    from homeassistant.exceptions import HomeAssistantError
    from custom_components.homycloud_local.coordinator import HomyCoordinator
    from custom_components.homycloud_local.climate import HomyClimate
    from custom_components.homycloud_local.number import HomyNumber


class FakeDds:
    instances = []

    def __init__(self, **kwargs):
        self.devices={d['id']:d for d in kwargs['devices']}
        self.store=StateStore();self.read_only=kwargs['read_only']
        self.commands=[];self.pending=[];self.stamp=1;self.feedback=True
        self.matched={}
        type(self).instances.append(self)

    def start(self):
        for key,value in {'switch':'false','temp_set':'21.0','temp_current':'24.0','level':'middle','mode':'cold','heating_temp_set_c':'26.0'}.items():
            self.store.update('fixture',key,value,self.stamp)

    def poll(self):
        while self.pending and self.feedback:
            did,key,value=self.pending.pop(0);self.stamp+=1
            raw=('true' if value else 'false') if type(value) is bool else str(value)
            self.store.update(did,key,raw,self.stamp)
        return True

    def request(self,did):
        self.matched[did] = set(self.store.values[did])

    def command(self,did,key,value):
        if self.read_only:raise AssertionError('Write from read-only worker')
        value=validate_command(self.devices[did],key,value)
        self.commands.append((key,value));self.pending.append((did,key,value))

    def close(self):pass


@unittest.skipUnless(HA_AVAILABLE,'Requires HA runtime; run on the isolated HA test environment')
class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        FakeDds.instances=[]
        self.folder=tempfile.TemporaryDirectory()
        self.hass=HomeAssistant(self.folder.name)
        self.entry=SimpleNamespace(entry_id='isolated_fixture',domain='homycloud_local',
                                  options={'enable_control':True},data={},pref_disable_polling=False,
                                  async_on_unload=lambda cb:None)
        device={'id':'fixture','name':'Fixture','kind':'climate','model':'Fixture',
                'entities':{'switch':{'component':'switch','name':'Power'},'ac':{'component':'climate','name':'AC'},'heating_temp_set_c':{'component':'number','name':'Heat target','extra':{'min':16,'max':35,'step':1,'unit_of_measurement':'°C'}}},
                'hvac':{'temperature':True,'mode':True,'fan':True,
                        'modes':{'off':None,'cool':'cold','heat':'heat','auto':'auto'}}}
        config={'devices':[device],'partition':'fixture','dds_xml':'unused'}
        self.entry.options['inventory_digest'] = fingerprint(config)
        self.entry.options['allowed_controls'] = list(controls(config))
        self.coordinator=HomyCoordinator(self.hass,self.entry,config)
        self.patcher=patch('custom_components.homycloud_local.coordinator.DdsClient',FakeDds)
        self.patcher.start()
        await self.coordinator.async_start()
        for _ in range(30):
            if self.coordinator.data['online']:break
            await asyncio.sleep(.1)
        self.assertEqual(self.coordinator.data['online'],['fixture'])
        self.client=FakeDds.instances[-1]

    async def asyncTearDown(self):
        await self.coordinator.async_stop()
        self.patcher.stop()
        await self.hass.async_stop()
        self.folder.cleanup()

    async def test_climate_waits_for_power_before_mode_and_maps_fan(self):
        import time
        original_snapshot=self.client.store.snapshot
        def delayed_snapshot():
            time.sleep(.03)
            return original_snapshot()
        self.client.store.snapshot=delayed_snapshot
        entity=HomyClimate(self.coordinator,'fixture','ac');entity.hass=self.hass
        await entity.async_set_hvac_mode('heat')
        self.assertEqual(self.client.commands[:2],[('switch',True),('mode','heat')])
        await entity.async_set_fan_mode('medium')
        await entity.async_set_temperature(temperature=22)
        self.assertEqual(entity.fan_mode,'medium')
        self.assertEqual(entity.native_target_temperature,22)
        self.assertEqual(str(entity.hvac_mode),'heat')
        for target in [23,24,25]:
            await entity.async_set_temperature(temperature=target)
            self.assertEqual(entity.native_target_temperature,target)

    async def test_missing_feedback_times_out_without_replay(self):
        self.client.feedback=False
        with self.assertRaises(HomeAssistantError):
            await self.coordinator.async_command('fixture','switch',True)
        self.assertEqual(self.client.commands,[('switch',True)])

    async def test_failed_send_releases_caller_and_is_never_replayed_on_reconnect(self):
        def fail_after_write(did, key, value):
            self.client.commands.append((key,value))
            raise OSError('Synthetic disconnect during the read after write')
        self.client.command=fail_after_write
        with self.assertRaisesRegex(HomeAssistantError, 'connection lost'):
            await asyncio.wait_for(self.coordinator.async_command('fixture','switch',True), 2)
        for _ in range(80):
            if len(FakeDds.instances)>1 and self.coordinator.data['online']:
                break
            await asyncio.sleep(.1)
        self.assertEqual(len(FakeDds.instances),2)
        self.assertEqual(self.client.commands,[('switch',True)])
        self.assertFalse(FakeDds.instances[-1].commands)
        self.assertEqual(self.coordinator.data['online'],['fixture'])

    async def test_inventory_change_revokes_legacy_and_bound_control(self):
        config = dict(self.coordinator.config,partition='other-fixture')
        changed = HomyCoordinator(self.hass,self.entry,config)
        self.assertTrue(changed.read_only)
        self.entry.options={'enable_control':True}
        legacy = HomyCoordinator(self.hass,self.entry,self.coordinator.config)
        self.assertTrue(legacy.read_only)

    async def test_unauthorized_entity_and_direct_calls_cannot_reach_worker(self):
        self.coordinator.grants=frozenset({('fixture','switch','switch')})
        climate=HomyClimate(self.coordinator,'fixture','ac')
        with self.assertRaises(HomeAssistantError):
            await climate.async_turn_on()
        with self.assertRaises(HomeAssistantError):
            await self.coordinator.async_command('fixture','temp_set',24)
        self.assertEqual(self.client.commands,[])
        await self.coordinator.async_command('fixture','switch',True)
        self.assertEqual(self.client.commands,[('switch',True)])

    async def test_pending_request_fails_on_unload_and_readonly_rejects(self):
        self.coordinator.read_only=True
        with self.assertRaises(HomeAssistantError):
            await self.coordinator.async_command('fixture','switch',True)
        self.assertEqual(self.client.commands,[])
        self.coordinator.read_only=False;self.client.feedback=False
        task=asyncio.create_task(self.coordinator.async_command('fixture','switch',True))
        await asyncio.sleep(.2)
        await self.coordinator.async_stop()
        with self.assertRaises(HomeAssistantError):await task
        self.assertTrue(self.coordinator._worker.done())


    async def test_number_state_is_scalar_and_does_not_shadow_value_property(self):
        entity=HomyNumber(self.coordinator,'fixture','heating_temp_set_c');entity.hass=self.hass
        self.assertEqual(entity.native_value,26.0)
        self.assertIsInstance(entity.value,(int,float))
        self.assertIsInstance(entity.state,(int,float))
        self.assertIsInstance(str(entity.state),str)

    async def test_radio_property_waits_for_physical_feedback_and_expires_independently(self):
        from .test_zigbee import fixture, report
        from custom_components.homycloud_local.protocol.zigbee import (
            ZigbeeReadback, validate_readback, property_available,
        )
        await self.coordinator.async_stop()
        devices, raw = fixture()
        for key, spec in devices[0]['entities'].items():
            spec['name'] = key
        self.coordinator.devices['fixture']['entities'].update(devices[0]['entities'])
        self.coordinator.config['zigbee_readback'] = validate_readback(raw, devices)
        self.entry.options['inventory_digest'] = fingerprint(self.coordinator.config)
        self.entry.options['allowed_controls'] = list(controls(self.coordinator.config))
        instances = []
        class PhysicalRadio(ZigbeeReadback):
            def __init__(self, config):
                super().__init__(config)
                self.physical = '0x00'; self.enabled = True
                self.subscribed = True; self.closed = False
                instances.append(self)
            def poll(self):
                if self.enabled:
                    self.receive(self.topic, __import__('json').dumps(report(raw=self.physical)).encode())
            def close(self):
                self.closed = True
                super().close()
        with patch('custom_components.homycloud_local.coordinator.ZigbeeReadback', PhysicalRadio):
            # Construct a new worker: stopped coordinators cannot be restarted.
            self.coordinator=HomyCoordinator(self.hass,self.entry,self.coordinator.config)
            await self.coordinator.async_start()
            await asyncio.sleep(.3)
            radio = instances[-1]
            self.assertEqual(self.coordinator.data['values']['fixture']['switch_1'], 'false')
            self.assertTrue(property_available(self.coordinator.data, 'fixture', 'switch_1'))
            task=asyncio.create_task(self.coordinator.async_command('fixture','switch_1',True))
            try:
                await asyncio.sleep(.4)
                self.assertFalse(task.done())  # DDS already echoed true, physical state is still false
                radio.physical = '0x01'
                await asyncio.wait_for(task, 2)
                self.assertEqual(self.coordinator.data['values']['fixture']['switch_1'], 'true')
                radio.enabled = False
                radio._disconnected(None,None,None,None,None)
                await asyncio.sleep(.3)
                self.assertFalse(property_available(self.coordinator.data, 'fixture', 'switch_1'))
                with self.assertRaises(HomeAssistantError):
                    await self.coordinator.async_command('fixture','switch_1',False)
            finally:
                await self.coordinator.async_stop()
                if not task.done():
                    await asyncio.gather(task,return_exceptions=True)
                self.assertTrue(radio.closed)

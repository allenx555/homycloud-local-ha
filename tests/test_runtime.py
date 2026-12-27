import copy
import json
from pathlib import Path
import tempfile
import unittest

from custom_components.homycloud_local.inventory import InventoryError, parse_json, validate_inventory
from custom_components.homycloud_local.runtime import load_runtime
from tools.check_inventory import summary


def inventory():
    return {'partition':'test-only','dds_xml':'<CycloneDDS/>',
            'devices':[{'id':'test-panel','name':'Panel','kind':'switch','entities':{
                'switch_1':{'name':'One','component':'switch'}}}]}


class RuntimeTests(unittest.TestCase):
    def test_load_and_summary_exclude_private_fields(self):
        source = dict(inventory(), mqtt_username='unused', mqtt_password='not-a-real-password')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'home.json'
            path.write_text(json.dumps(source), encoding='utf-8-sig')
            self.assertEqual(load_runtime(path), inventory())
            self.assertEqual(summary(path), {'valid': True, 'devices': 1, 'entities': 1,
                                              'platforms': {'switch': 1}})

    def test_unedited_example_and_duplicate_json_keys(self):
        path = Path(__file__).resolve().parents[1] / 'examples/inventory.example.json'
        with self.assertRaisesRegex(InventoryError, 'partition'):
            load_runtime(path)
        with self.assertRaisesRegex(InventoryError, 'duplicate key'):
            parse_json('{"name":"a","name":"b"}')

    def test_malformed_fields_are_rejected_before_devices_are_indexed(self):
        valid = inventory()
        device = valid['devices'][0]
        cases = [
            [], {}, None, dict(valid, devices=[]), dict(valid, devices=[device, copy.deepcopy(device)]),
            dict(valid, devices=[{}]), dict(valid, devices=[None]), dict(valid, partition='*'),
            dict(valid, dds_xml='bad'), dict(valid, dds_xml='<fake/>'),
            dict(valid, dds_xml='<!DOCTYPE a><CycloneDDS/>'),
        ]
        cases.extend(dict(valid,devices=[dict(device,**changes)]) for changes in (
            {'name':''}, {'id':None}, {'entities':{}}, {'entities':{'a':[]}},
            {'query_keys':['a','a']}, {'query_keys':'a'}, {'schedule_entities':[1]},
            {'invert_position':'false'}, {'invert_position':1}, {'invert_position':None},
            {'hvac':{'mode':1}}, {'entities':{'a':{'component':'light','name':'lamp'}}},
            {'entities':{'t':{'component':'number','name':'T','extra':{'min':1,'max':3,'step':0}}}},
            {'entities':{'s':{'component':'select','name':'S','extra':{'options':['low','low']}}}},
        ))
        for case in cases:
            with self.subTest(case=case), self.assertRaises(InventoryError) as err:
                validate_inventory(case)
            self.assertNotIn('test-panel', str(err.exception))

    def test_versioned_and_legacy_inventories(self):
        legacy = inventory()
        self.assertNotIn('schema_version', validate_inventory(legacy))
        self.assertEqual(validate_inventory(dict(legacy, schema_version=1))['schema_version'], 1)
        for version in (0, 2, '1', True, None, 1.0):
            with self.assertRaisesRegex(InventoryError, 'schema_version'):
                validate_inventory(dict(legacy, schema_version=version))

    def test_explicit_cover_direction_is_a_boolean(self):
        valid = inventory()
        device = valid['devices'][0]
        device.update(kind='cover', entities={'percent_control':{'component':'cover','name':'Cover'}})
        for flag in (False, True):
            device['invert_position'] = flag
            self.assertIs(validate_inventory(valid)['devices'][0]['invert_position'], flag)

    def test_optional_readback_keeps_only_validated_configuration(self):
        from .test_zigbee import fixture
        devices, readback = fixture()
        devices[0]['name'] = 'Test panel'
        for key,entity in devices[0]['entities'].items():
            entity['name'] = key
        readback['mqtt_password'] = 'discard-test-secret'
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'private.json'
            path.write_text(json.dumps({'devices':devices,'partition':'fixture','dds_xml':'<CycloneDDS/>',
                                        'zigbee_readback':readback}),encoding='utf-8')
            loaded=load_runtime(path)
            self.assertEqual(loaded['zigbee_readback']['host'], '192.0.2.1')
            self.assertNotIn('mqtt_password',loaded['zigbee_readback'])

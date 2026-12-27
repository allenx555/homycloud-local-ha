"""Authorization is local, per entity and bound to the validated inventory."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import json
import tempfile
import unittest

from custom_components.homycloud_local.diagnostics import diagnostic_summary
from custom_components.homycloud_local.inventory import InventoryError
from custom_components.homycloud_local.permissions import controls, granted
from custom_components.homycloud_local.profiles import generate_inventory
from custom_components.homycloud_local.reconfigure import change_gateway, entity_keys, prepare_change, save_change
from custom_components.homycloud_local.runtime import fingerprint, load_runtime, save_new
from tests.test_setup import household


class PermissionTests(unittest.TestCase):
    def setUp(self):
        self.config=generate_inventory(household('panel_2','cover','ac_full','temperature'))
        choices=controls(self.config)
        self.lookup={item.entity:key for key,item in choices.items()}
        self.options={'enable_control':True,'inventory_digest':fingerprint(self.config),
                      'allowed_controls':[self.lookup['switch_1']]}

    def test_channel_permission_and_fail_closed_on_change(self):
        permitted = granted(self.config,self.options)
        self.assertEqual(permitted,{('fixture-0','switch_1','switch_1')})
        self.assertNotIn('temp_current',self.lookup)
        for changes in ({'enable_control':False},{'allowed_controls':['missing']},
                        {'allowed_controls':[]},{'inventory_digest':'other'}):
            self.assertFalse(granted(self.config,dict(self.options,**changes)))
        other=deepcopy(self.config)
        other['devices'][1]['invert_position']=True
        self.assertFalse(granted(other,self.options))
        self.assertFalse(granted(self.config,{'enable_control':True}))

    def test_climate_and_cover_do_not_unlock_unrelated_switches(self):
        options = dict(self.options, allowed_controls=[self.lookup['ac'],self.lookup['percent_control']])
        legacy=granted(self.config,options)
        self.assertIn(('fixture-2','ac','switch'),legacy)
        self.assertNotIn(('fixture-1','percent_control','control'),legacy)
        options['cover_direction_confirmed'] = True
        enabled=granted(self.config,options)
        self.assertIn(('fixture-2','ac','switch'),enabled)
        self.assertIn(('fixture-2','ac','level'),enabled)
        self.assertIn(('fixture-1','percent_control','control'),enabled)
        self.assertNotIn(('fixture-2','switch_air','switch_air'),enabled)
        self.assertNotIn(('fixture-2','switch','switch'),enabled)

    def test_new_grant_requires_a_matching_field_and_a_valid_state(self):
        from custom_components.homycloud_local.permissions import can_authorize
        choices = controls(self.config)
        first, second = (choices[self.lookup[f'switch_{index}']] for index in (1,2))
        did = first.did
        state = {'online':[did], 'matched':[], 'matched_fields':{},
                 'values':{did:{'switch_1':'false','switch_2':'true'}}}
        self.assertFalse(can_authorize(first,state))
        state.update(matched=[did], matched_fields={did:('switch_1',)})
        self.assertTrue(can_authorize(first,state))
        self.assertFalse(can_authorize(second,state))
        state['values'][did]['switch_1']='unknown'
        self.assertFalse(can_authorize(first,state))
        state.update(radio_managed={did:['switch_2']}, radio_online={did:[]})
        self.assertFalse(can_authorize(second,state))
        state['radio_online'][did].append('switch_2')
        self.assertTrue(can_authorize(second,state))

    def test_diagnostics_do_not_serialize_private_data(self):
        co=SimpleNamespace(config=self.config,devices={d['id']:d for d in self.config['devices']},
                           data={'online':['fixture-0'],'matched':['fixture-0'],'values':{
                               'fixture-0':{'secret_key':'private-value'}}},read_only=False,
                           _worker=None,grants=granted(self.config,self.options),failures=2,
                           _commands=SimpleNamespace(qsize=lambda:3))
        summary=diagnostic_summary(co)
        self.assertEqual((summary['devices'],summary['online'],summary['authorized_entities']),(4,1,1))
        for token in ['fixture','private-value','192.168','Device 0','secret_key','partition',
                      'dds_xml','inventory_digest',self.options['allowed_controls'][0]]:
            self.assertNotIn(token,json.dumps(summary))
        self.assertFalse(diagnostic_summary(None)['loaded'])


class ReconfigureTests(unittest.TestCase):
    def test_change_preview_counts_entities_without_returning_labels(self):
        from custom_components.homycloud_local.reconfigure import change_counts
        old = generate_inventory(household('panel_2','cover','thermostat','temperature'))
        new = deepcopy(old)
        new['devices'][0]['name'] = 'Private label'
        new['devices'][1]['invert_position'] = True
        new['devices'][2]['hvac']['temperature'] = False
        new['devices'][3]['id'] = 'changed'
        self.assertEqual(change_counts(old,new),
                         {'added':1,'removed':1,'renamed':2,'changed':2})

    def test_radio_follows_only_the_same_gateway(self):
        source=generate_inventory(household('panel_1'))
        source['zigbee_readback']={'host':'192.168.222.10','gateway_eui':'0000000000000001',
            'devices':{'fixture-0':{'eui64':'0000000000000002','endpoints':{'1':'switch_1'}}}}
        changed=change_gateway(source,'192.168.222.25')
        self.assertEqual(changed['zigbee_readback']['host'],'192.168.222.25')
        source['zigbee_readback']['host']='192.168.222.20'
        changed=change_gateway(source,'192.168.222.25')
        self.assertEqual(changed['zigbee_readback']['host'],'192.168.222.20')

    def test_new_ip_preserves_previous_file_ids_and_attributes(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/'inventory.json'
            prev = generate_inventory(household('panel_2','cover','ac'))
            save_new(path,prev)
            raw = path.read_bytes()
            updated, original = prepare_change(root, path.name, '192.168.222.25')
            self.assertIn('192.168.222.25',updated['dds_xml'])
            self.assertEqual(entity_keys(prev),entity_keys(updated))
            target = save_change(root,path.name,original,updated)
            self.assertNotEqual(target,path.name)
            self.assertEqual(path.read_bytes(),raw)
            self.assertEqual(load_runtime(Path(root)/target),updated)
            path.write_text(json.dumps(dict(prev,partition='changed')),encoding='utf-8')
            with self.assertRaises(InventoryError):
                save_change(root,path.name,original,updated)

    def test_no_guessing_on_custom_peer_networks(self):
        source=generate_inventory(household('panel_1'))
        source['dds_xml']='<CycloneDDS/>'
        with self.assertRaisesRegex(InventoryError,'Peer'):
            change_gateway(source,'192.168.222.3')

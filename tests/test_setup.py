"""Exercise offline import and one-shot handshakes using only synthetic households."""
import json
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree

from custom_components.homycloud_local.inventory import InventoryError, validate_inventory
from custom_components.homycloud_local.profiles import PROFILES, generate_inventory, network_xml
from custom_components.homycloud_local.protocol.native import NativeError
from custom_components.homycloud_local.protocol.probe import ProbeError, probe_inventory
from custom_components.homycloud_local.runtime import fingerprint, inventory_path, load_runtime, save_new


def household(*profiles):
    return {'gateway':'192.168.222.10', 'partition':'fixture-only',
            'devices':[{'id':f'fixture-{i}', 'name':f'Device {i}','profile':name}
                       for i,name in enumerate(profiles)]}


class SetupTests(unittest.TestCase):
    def test_only_unambiguous_product_labels_can_select_a_profile(self):
        from custom_components.homycloud_local.profiles import expand_device
        for index in (1,2,3):
            row={'id':'fixture','name':'Panel','model':f'{index}键开关'}
            self.assertEqual(len(expand_device(row)['entities']), index)
        for model in ('温控面板','unknown',''):
            with self.assertRaisesRegex(InventoryError,'profile'):
                expand_device(dict(row,model=model,profile='by_model'))

    def test_thermostat_profiles_do_not_invent_missing_controls(self):
        variants=('thermostat_aux','thermostat_full','combo','combo_no_target')
        devices=generate_inventory(household(*variants))['devices']
        self.assertEqual([len(d['entities']) for d in devices],[6,8,9,8])
        self.assertFalse(devices[0]['hvac']['fan'])
        self.assertNotIn('heating_temp_set_c',devices[0]['entities'])
        self.assertFalse(devices[3]['hvac']['temperature'])
        self.assertNotIn('temp_set',devices[3]['query_keys'])

    def test_every_template_has_a_valid_inventory_and_network(self):
        from custom_components.homycloud_local.profiles import profile_coverage
        source = household(*PROFILES)
        result = generate_inventory(source)
        self.assertEqual(profile_coverage(result), {'unique':len(PROFILES),'unknown':0,'ambiguous':0})
        self.assertEqual(len(result['devices']), len(PROFILES))
        root = ElementTree.fromstring(result['dds_xml'])
        self.assertEqual(root.find('./Domain/Discovery/Peers/Peer').get('Address'),source['gateway'])
        self.assertEqual(root.findtext('./Domain/Discovery/Ports/DomainGain'),'0')
        self.assertEqual(root.find('./Domain/General/Interfaces/NetworkInterface').get('autodetermine'),'true')
        self.assertIn('address="192.168.222.2"',network_xml(source['gateway'],'192.168.222.2'))
        self.assertEqual(validate_inventory(result), result)

    def test_invalid_address_or_ambiguous_rows_never_create_inventory(self):
        for ip in ('0.0.0.0','203.0.113.7','127.0.0.1','bad',None,'224.0.0.1'):
            with self.assertRaises(InventoryError):
                network_xml(ip)
        for key, value in [('invert_position','false'),('profile','automatic'),('id',' '),
                           ('id','REPLACE_WITH_ID'),('password','not-a-password')]:
            source=household('cover')
            source['devices'][0][key]=value
            with self.assertRaises(InventoryError):
                generate_inventory(source)
        data=household('panel_1','panel_2')
        data['devices'][1]['id']=data['devices'][0]['id']
        with self.assertRaises(InventoryError):
            generate_inventory(data)

    def test_local_files_stay_private_and_cannot_be_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            for bad in ['../inventory.json','custom_components/home.json','.storage/a.json',
                        'deps/a.json','configuration.yaml']:
                with self.assertRaises(InventoryError):
                    inventory_path(directory,bad)
            path=inventory_path(directory,'homycloud_local/inventory.json')
            first=generate_inventory(household('panel_1'))
            second=generate_inventory(household('cover'))
            save_new(path,first)
            with self.assertRaises(FileExistsError):
                save_new(path,second)
            self.assertEqual(load_runtime(path),first)
            self.assertEqual(len(list(path.parent.iterdir())),1)
            self.assertNotEqual(fingerprint(first),fingerprint(second))
            self.assertEqual(fingerprint(first),fingerprint(json.loads(json.dumps(first,sort_keys=True))))


class HandshakeTests(unittest.TestCase):
    def run_probe(self, **kwargs):
        now = [0.]
        def sleep(seconds):
            now[0] += seconds
        def factory(**params):
            self.assertTrue(params['read_only'])
            return self
        return probe_inventory(generate_inventory(household('panel_1','cover')), factory=factory,
                               timeout=4,clock=lambda:now[0],sleep=sleep,**kwargs)

    def setUp(self):
        self.matched={}
        self.change=None
        self.read_only=True
        self.closed=False

    def start(self):
        pass

    def poll(self):
        pass

    def request(self,did):
        if did=='fixture-0':
            self.matched[did]={'switch_1'}

    def close(self):
        self.closed=True

    def test_partial_online_is_explicit_and_read_only(self):
        report=self.run_probe()
        self.assertEqual((report.configured,report.matched,report.attributes),(2,1,1))
        self.assertTrue(self.closed)

    def test_zero_matched_queries_returns_connection_error(self):
        self.request=lambda did:None
        with self.assertRaisesRegex(ProbeError,'cannot_connect'):
            self.run_probe()
        self.assertTrue(self.closed)

    def test_failures_are_classified_without_leaking_raw_messages(self):
        def missing():
            raise NativeError('runtime_missing')
        self.start=missing
        with self.assertRaisesRegex(NativeError,'runtime_missing'):
            self.run_probe()
        self.assertTrue(self.closed)
        def broken():
            raise OSError('private details')
        self.start=broken
        with self.assertRaisesRegex(ProbeError,'^dds_error$'):
            self.run_probe()
        self.assertTrue(self.closed)

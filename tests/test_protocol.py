import unittest
from custom_components.homycloud_local.protocol.state import StateStore, validate_command
from custom_components.homycloud_local.protocol.client import DdsClient


class ProtocolTests(unittest.TestCase):
    def test_lifecycle_samples_do_not_discard_following_attribute_data(self):
        from types import SimpleNamespace as S
        import time
        class Reader:
            def __init__(self, samples): self.samples=samples
            def take(self, count):
                samples,self.samples=self.samples,[]
                return samples
        invalid=S(sample_info=S(valid_data=False),key_sample=None)
        client=DdsClient(devices=[{'id':'fake','entities':{}}],partition='fake',xml='unused')
        client.pending['request']=('fake',time.monotonic())
        client.report=Reader([invalid,S(deviceId='fake',dpName='switch_1',dpValue='true',timeStamp=200)])
        client.response=Reader([invalid,S(messageId='request',deviceId='fake',dpResultArr='{"switch_2":{"value":"false","time":"200"}}')])
        self.assertTrue(client.poll())
        self.assertEqual(client.store.snapshot()['fake'],{'switch_1':'true','switch_2':'false'})
        self.assertNotIn('request',client.pending)

    def test_empty_or_malformed_reply_keeps_request_for_valid_reply(self):
        from types import SimpleNamespace as S
        import time
        class Reader:
            def __init__(self,samples): self.samples=samples
            def take(self,count):
                samples,self.samples=self.samples,[]
                return samples
        for payload in ('{}','[]','not-json','{"switch_1":{}}'):
            with self.subTest(payload=payload):
                client=DdsClient(devices=[{'id':'fake','entities':{}}],partition='fake',xml='unused')
                client.pending['request']=('fake',time.monotonic())
                client.report=Reader([])
                client.response=Reader([S(messageId='request',deviceId='fake',dpResultArr=payload)])
                self.assertFalse(client.poll())
                self.assertIn('request',client.pending)
                self.assertNotIn('fake',client.store.last_seen)
                client.response=Reader([S(messageId='request',deviceId='fake',dpResultArr='{"switch_1":{"value":"true","time":"200"}}')])
                self.assertTrue(client.poll())
                self.assertEqual(client.store.snapshot()['fake']['switch_1'],'true')

    def test_empty_reply_request_still_expires(self):
        from types import SimpleNamespace as S
        import time
        class Reader:
            def take(self,count): return []
        client=DdsClient(devices=[{'id':'fake','entities':{}}],partition='fake',xml='unused')
        client.pending['expired']=('fake',time.monotonic()-16)
        client.report=client.response=Reader()
        client.poll()
        self.assertEqual(client.pending,{})

    def test_delayed_query_cannot_restore_old_temperature(self):
        store=StateStore()
        self.assertTrue(store.update('a','temp_set','18',200))
        self.assertFalse(store.update('a','temp_set','17',100))
        self.assertEqual(store.snapshot()['a']['temp_set'],'18')
        self.assertFalse(store.update('a','temp_set','17',None))

    def test_only_declared_query_fields_prove_a_connection(self):
        from types import SimpleNamespace as S
        import time
        client=DdsClient(devices=[{'id':'d','entities':{'switch':{}}}],partition='fixture',xml='unused')
        client.pending['r']=('d',time.monotonic())
        client.report=S(take=lambda n:[])
        def reply(payload):
            client.response=S(take=lambda n:[S(deviceId='d',messageId='r',dpResultArr=payload)])
            return client.poll()
        for body in ('{"unrelated":{"value":42}}','{"switch":{"value":null}}',
                     '{"switch":{"value":NaN}}','{"switch":{"value":1e400}}'):
            self.assertFalse(reply(body))
            self.assertFalse(client.matched)
        self.assertTrue(reply('{"switch":{"value":false}}'))
        self.assertEqual(client.matched,{'d':{'switch'}})
        self.assertEqual(client.store.snapshot()['d']['switch'],'false')

    def test_unrelated_or_empty_reports_do_not_mark_the_device_online(self):
        from types import SimpleNamespace as S
        d = {'id':'panel','entities':{'switch_1':{}},'query_keys':['switch_1','mode']}
        client = DdsClient(devices=[d],partition='home',xml='unused')
        client.response = S(take=lambda n:[])
        def report(name, value):
            return S(deviceId='panel', dpName=name, dpValue=value, timeStamp=1)
        client.report = S(take=lambda n:[report('other','false'),report('switch_1',' ')])
        self.assertFalse(client.poll())
        self.assertNotIn('panel',client.store.last_seen)
        client.report = S(take=lambda n:[report('mode','cold'),report('switch_1',False)])
        self.assertTrue(client.poll())
        self.assertEqual(client.store.snapshot()['panel'],{'mode':'cold','switch_1':'false'})

    def test_conflicting_equal_timestamp_does_not_change_state(self):
        store=StateStore();store.update('a','control','stop',200)
        self.assertFalse(store.update('a','control','open',200))
        self.assertEqual(store.snapshot()['a']['control'],'stop')

    def test_cache_hits_are_not_fresh_and_rejected_packets_do_not_extend_liveness(self):
        from unittest.mock import patch
        store = StateStore()
        with patch('time.monotonic',return_value=5):
            store.update('a','switch','true',21)
        sample = store.values['a']['switch']
        with patch('time.monotonic',return_value=105):
            store.update('a','switch','false',20)
            store.update('a','switch','false',21)
            self.assertEqual(store.last_seen['a'],5)
            store.update('a','switch','true',21)
            self.assertEqual(store.last_seen['a'],105)
            self.assertIs(store.values['a']['switch'],sample)

    def test_late_reply_and_pre_command_query_are_distinguished(self):
        from types import SimpleNamespace as S
        from unittest.mock import patch
        from custom_components.homycloud_local.protocol.feedback import confirmed
        client = DdsClient(devices=[{'id':'fake','entities':{}}],partition='fixture',xml='unused')
        client.pending = {'expired':('fake',1), 'pending':('fake',17)}
        def reply(mid, value):
            return S(deviceId='fake',messageId=mid,dpResultArr='{"switch":{"value":"'+value+'"}}')
        client.report = S(take=lambda n:[])
        client.response = S(take=lambda n:[reply('expired','false'),reply('pending','true')])
        with patch('time.monotonic',return_value=20):
            self.assertTrue(client.poll())
        self.assertFalse(client.pending)
        attrs = client.store.values['fake']
        self.assertEqual(attrs['switch'].queried_at,17)
        self.assertFalse(confirmed(attrs,'switch',True,18,{}))
        self.assertTrue(confirmed(attrs,'switch',True,16,{}))

    def test_switch_does_not_accept_numeric_or_text_booleans(self):
        device={'entities':{'switch':{'component':'switch'}}}
        self.assertIs(validate_command(device,'switch',False),False)
        for value in [0,1,'false','ON',None]:
            with self.subTest(value=value),self.assertRaises(ValueError):validate_command(device,'switch',value)

    def test_cover_command_bounds_and_stop(self):
        d={'kind':'cover','entities':{}}
        self.assertEqual(validate_command(d,'control','stop'),'stop')
        self.assertEqual(validate_command(d,'percent_control',99),99)
        for value in [-1,100,True,float('nan'),'50']:
            with self.subTest(value=value),self.assertRaises(ValueError):validate_command(d,'percent_control',value)

    def test_read_only_client_cannot_write_even_before_start(self):
        client=DdsClient(devices=[{'id':'fake','entities':{}}],partition='fake',xml='<CycloneDDS/>')
        with self.assertRaises(PermissionError):client.command('fake','switch',True)
        self.assertIsNone(client.change)

    def test_unknown_capability_and_temperature_limits(self):
        d={'entities':{},'hvac':{'temperature':True}}
        self.assertEqual(validate_command(d,'temp_set',21),21.0)
        for value in [True,15,31,21.5,float('inf')]:
            with self.subTest(value=value),self.assertRaises(ValueError):validate_command(d,'temp_set',value)
        with self.assertRaises(ValueError):validate_command(d,'mode','heat')

    def test_snapshot_is_detached(self):
        store=StateStore();store.update('a','switch','false',1);snapshot=store.snapshot()
        snapshot['a']['switch']='true'
        self.assertEqual(store.snapshot()['a']['switch'],'false')


    def test_unrelated_query_response_does_not_consume_pending_request(self):
        from types import SimpleNamespace
        import time
        class Reader:
            def __init__(self, samples): self.samples=samples
            def take(self, count):
                samples,self.samples=self.samples,[]
                return samples
        client=DdsClient(devices=[{'id':'fake','entities':{}}],partition='fake',xml='<CycloneDDS/>')
        client.pending['request']=('fake',time.monotonic())
        client.report=Reader([])
        client.response=Reader([SimpleNamespace(messageId='request',deviceId='other',dpResultArr='{}')])
        self.assertFalse(client.poll())
        self.assertIn('request',client.pending)
        client.response=Reader([SimpleNamespace(messageId='request',deviceId='fake',dpResultArr='{"switch":{"value":"false","time":"200"}}')])
        self.assertTrue(client.poll())
        self.assertNotIn('request',client.pending)
        self.assertEqual(client.store.snapshot()['fake']['switch'],'false')

    def test_malformed_response_does_not_crash_worker(self):
        from types import SimpleNamespace
        import time
        class Reader:
            def __init__(self,samples): self.samples=samples
            def take(self,count): return self.samples
        client=DdsClient(devices=[{'id':'fake','entities':{}}],partition='fake',xml='<CycloneDDS/>')
        client.pending['request']=('fake',time.monotonic());client.report=Reader([])
        client.response=Reader([SimpleNamespace(messageId='request',deviceId='fake',dpResultArr='[]')])
        self.assertFalse(client.poll())
        self.assertEqual(client.store.snapshot(),{})


if __name__=='__main__':unittest.main()

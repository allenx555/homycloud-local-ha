"""Verify a clean release with a simulated DDS peer on loopback only.

Only query and query-response writers exist. Never create a ChangeAttribute writer.
Run in CI in a container with --network none and no home data mounted.
"""
import importlib.util
import json
import platform
import sys

from custom_components.homycloud_local.check_home import summary
from custom_components.homycloud_local.protocol.client import DdsClient, TOPIC_NAMES
from custom_components.homycloud_local.protocol.native import ensure_native, runtime_info
from custom_components.homycloud_local.protocol.probe import probe_inventory

XML = ('<CycloneDDS><Domain Id="2031">'
       '<General><Interfaces><NetworkInterface name="lo"/></Interfaces>'
       '<AllowMulticast>false</AllowMulticast></General>'
       '<Discovery><ParticipantIndex>none</ParticipantIndex>'
       '<Ports><Base>27710</Base><DomainGain>0</DomainGain></Ports></Discovery>'
       '</Domain></CycloneDDS>')


class LocalPeer(DdsClient):
    """Exercise serialization and matching without any gateway, host or configuration."""
    def start(self):
        assert self.read_only and self.xml == XML and self.partition.startswith('fixture-')
        super().start()
        assert self.change is None and len(self.types) == 4
        assert 'LanProto_ChangeAttribute' not in self.topics
        from cyclonedds.pub import DataWriter
        from cyclonedds.sub import DataReader
        from cyclonedds.qos import Policy, Qos
        qos = Qos(Policy.Partition([self.partition]), Policy.Durability.Volatile,
                  Policy.Reliability.BestEffort, Policy.History.KeepLast(20))
        self.requests = DataReader(self.participant, self.topics[TOPIC_NAMES[1]], qos=qos)
        self.replies = DataWriter(self.participant, self.topics[TOPIC_NAMES[2]], qos=qos)

    def poll(self):
        for request in self.requests.take(20):
            if not request.sample_info.valid_data:
                continue
            reply = self.types[TOPIC_NAMES[2]]
            data = {key:{'value':'false','time':'100'} for key in json.loads(request.dpNameJsonArr)}
            for did, payload in [('unrelated',data),(request.deviceId,{}),(request.deviceId,data)]:
                self.replies.write(reply(deviceId=did, messageId=request.messageId,
                                         reqLeaderAddr=request.reqLeaderAddr,
                                         dpResultArr=json.dumps(payload)))
        return super().poll()

    def close(self):
        self.requests = self.replies = None
        super().close()


def main():
    assert importlib.util.find_spec('cyclonedds') is None, 'A separate DDS installation is present'
    original_path = list(sys.path)
    selected = ensure_native()
    assert selected.endswith('_' + platform.machine()), selected
    assert original_path == sys.path
    results = []
    for count in (1,3):
        devices = [{'id':f'panel-{i}','entities':{'switch_1':{},'switch_2':{}}} for i in range(count)]
        config = {'devices':devices, 'partition':f'fixture-{count}', 'dds_xml':XML}
        report = probe_inventory(config, factory=LocalPeer, timeout=6, watch=count==1)
        assert (report.matched, report.attributes) == (count,2*count)
        output = summary(report)
        assert output['status'] == 'matched' and output['returned_switches'] == 0
        assert 'fixture-' not in json.dumps(output)
        results.append(report.matched)
    print(json.dumps(dict(runtime_info(), loopback_matches=results, control_writer=False)))


if __name__ == '__main__':
    main()

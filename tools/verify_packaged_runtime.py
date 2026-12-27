"""Run beside a clean, unpacked custom_components tree, on loopback only."""
import importlib.util
import json
import platform
import sys

from custom_components.homycloud_local.protocol.client import DdsClient
from custom_components.homycloud_local.protocol.native import ensure_native, runtime_info


def main():
    assert importlib.util.find_spec('cyclonedds') is None, 'A separate DDS installation is present'
    original_path = list(sys.path)
    selected = ensure_native()
    assert selected.endswith('_' + platform.machine()), selected
    assert original_path == sys.path
    xml = ('<CycloneDDS><Domain Id="2031">'
           '<General><Interfaces><NetworkInterface name="lo"/></Interfaces>'
           '<AllowMulticast>false</AllowMulticast></General>'
           '<Discovery><ParticipantIndex>none</ParticipantIndex>'
           '<Ports><Base>27710</Base><DomainGain>0</DomainGain></Ports></Discovery>'
           '</Domain></CycloneDDS>')
    for _ in range(2):
        client = DdsClient(devices=[{'id':'simulated','entities':{'switch_1':{}}}],
                           partition='isolated-ci', xml=xml, read_only=True)
        try:
            client.start()
            assert client.change is None and len(client.types) == 4
            client.request('simulated')
            client.poll()
            assert not client.store.values
        finally:
            client.close()
    print(json.dumps(dict(runtime_info(), loopback_starts=2, control_writer=False)))


if __name__ == '__main__':
    main()

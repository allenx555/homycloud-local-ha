"""A bounded read-only handshake. Runs off HA's event loop."""
from dataclasses import dataclass
import time

from .client import DdsClient
from .native import NativeError


class ProbeError(RuntimeError):
    """Stable, non-sensitive code suitable for translation."""


@dataclass(frozen=True)
class ProbeResult:
    configured: int
    matched: int
    attributes: int


def probe_inventory(config, *, factory=None, timeout=12, clock=time.monotonic, sleep=time.sleep):
    """Only count values from a matched request, never unprompted device reports."""
    devices = config['devices']
    client = (factory or DdsClient)(devices=devices, partition=config['partition'],
                                   xml=config['dds_xml'], read_only=True)
    try:
        client.start()
        if not client.read_only or client.change is not None:
            raise ProbeError('runtime_conflict')
        start = clock()
        schedule = list(devices)
        next_send = start + 1.5
        spacing = min(0.15, max(0.02, (timeout - 3) / len(schedule)))
        while clock() - start < timeout:
            now = clock()
            if schedule and now >= next_send:
                client.request(schedule.pop(0)['id'])
                next_send = now + spacing
            client.poll()
            if len(client.matched) == len(devices):
                break
            sleep(0.05)
        if not client.matched:
            raise ProbeError('cannot_connect')
        return ProbeResult(len(devices), len(client.matched), sum(map(len,client.matched.values())))
    except (NativeError, ProbeError):
        raise
    except Exception:
        raise ProbeError('dds_error') from None
    finally:
        client.close()

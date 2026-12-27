"""Bounded read-only checks. Run outside the HA event loop."""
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
    requested_fields: int
    queried_devices: int
    first_reply_ms: int | None
    changed_switches: int
    returned_switches: int


class _SwitchObservations:
    """Count distinct matched channels, without exporting identifiers or values."""

    def __init__(self, devices):
        self.switches = [(d['id'], key) for d in devices for key, spec in d['entities'].items()
                         if spec.get('component') == 'switch']
        self.initial = {}
        self.changed = set()
        self.returned = set()

    def observe(self, client):
        for pair in self.switches:
            did, key = pair
            if key not in client.matched.get(did, ()):
                continue
            sample = client.store.values.get(did, {}).get(key)
            if not sample or sample.value not in ('true', 'false'):
                continue
            if self.initial.setdefault(pair, sample.value) != sample.value:
                self.changed.add(pair)
            elif pair in self.changed:
                self.returned.add(pair)


def probe_inventory(config, *, factory=None, timeout=12, clock=time.monotonic,
                    sleep=time.sleep, watch=False):
    """Require a matched query. The optional CLI observation uses the full window."""
    devices = config['devices']
    client = (factory or DdsClient)(devices=devices, partition=config['partition'],
                                   xml=config['dds_xml'], read_only=True)
    observations = _SwitchObservations(devices) if watch else None
    try:
        client.start()
        if not client.read_only or client.change is not None:
            raise ProbeError('runtime_conflict')
        start = clock()
        first_reply_ms = None
        queried = set()
        due = {d['id']: start + 1.5 for d in devices}
        spacing = min(0.15, max(0.02, (timeout - 3) / len(devices)))
        next_send = start + 1.5
        while clock() - start < timeout:
            now = clock()
            if now >= next_send:
                for did in due:
                    if due[did] <= now:
                        client.request(did)
                        queried.add(did)
                        due[did] = now + 30 if watch else float('inf')
                        next_send = now + spacing
                        break
            client.poll()
            if client.matched and first_reply_ms is None:
                first_reply_ms = round((clock() - start) * 1000)
            if observations is not None:
                observations.observe(client)
            elif len(client.matched) == len(devices):
                break
            sleep(min(.05, spacing))
        if not client.matched and not watch:
            raise ProbeError('cannot_connect')
        return ProbeResult(
            configured=len(devices), matched=len(client.matched),
            attributes=sum(map(len, client.matched.values())),
            requested_fields=sum(len(d.get('query_keys', d['entities'])) for d in devices),
            queried_devices=len(queried), first_reply_ms=first_reply_ms,
            changed_switches=len(observations.changed) if observations else 0,
            returned_switches=len(observations.returned) if observations else 0,
        )
    except (NativeError, ProbeError):
        raise
    except Exception:
        raise ProbeError('dds_error') from None
    finally:
        client.close()

"""Redacted HA diagnostics. Build a new aggregate, never return raw entry data."""
from collections import Counter
import platform
import sys

from .const import PLATFORMS
from .protocol.native import runtime_info


def diagnostic_summary(coordinator):
    result = {'python':f'{sys.version_info.major}.{sys.version_info.minor}',
              'architecture':platform.machine(), 'runtime':runtime_info(),
              'loaded':coordinator is not None}
    if coordinator is None:
        return result
    devices = coordinator.devices
    values = coordinator.data.get('values', {})
    online = set(coordinator.data.get('online', [])) & devices.keys()
    counts = Counter(spec['component'] for device in devices.values()
                     for spec in device['entities'].values())
    result.update(
        worker_running=bool(coordinator._worker and not coordinator._worker.done()),
        read_only=coordinator.read_only,
        authorized_entities=len({(did, source) for did, source, _ in coordinator.grants}),
        devices=len(devices), online=len(online),
        entities={name:counts[name] for name in PLATFORMS},
        observed_fields=sum(len(values.get(did,{})) for did in devices),
        failures=coordinator.failures, pending_commands=coordinator._commands.qsize(),
        matched_queries=len(coordinator.data.get('matched', [])))
    return result


async def async_get_config_entry_diagnostics(hass, entry):
    return diagnostic_summary(getattr(entry,'runtime_data',None))

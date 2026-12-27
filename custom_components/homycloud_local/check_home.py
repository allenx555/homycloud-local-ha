"""Optional local DDS check. Only the aggregate JSON on stdout is for sharing."""
import argparse
import json
from pathlib import Path
import platform

from .protocol.native import NativeError, runtime_info
from .protocol.probe import ProbeError, probe_inventory
from .runtime import load_runtime


def summary(report):
    """Represent only counts. A switch returning to its initial value is not action proof."""
    if not report.matched:
        status = 'no_reply'
    elif report.matched < report.configured or report.attributes < report.requested_fields:
        status = 'partial'
    else:
        status = 'matched'
    return {
        'status': status,
        'integration': json.loads(Path(__file__).with_name('manifest.json').read_text('utf-8'))['version'],
        'python': platform.python_version(),
        'architecture': platform.machine(),
        'runtime': runtime_info(),
        'read_only': True, 'control_writer_created': False,
        'configured_devices': report.configured,
        'queried_devices': report.queried_devices,
        'responding_devices': report.matched,
        'expected_attributes': report.requested_fields,
        'attribute_count': report.attributes,
        'first_reply_ms': report.first_reply_ms,
        'changed_switches': report.changed_switches,
        'returned_switches': report.returned_switches,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inventory', required=True)
    parser.add_argument('--seconds', type=float, default=15)
    args = parser.parse_args(argv)
    if not 3 <= args.seconds <= 300:
        parser.error('--seconds must be between 3 and 300')
    try:
        config = load_runtime(args.inventory)
    except (OSError, ValueError, RecursionError):
        print(json.dumps({'status': 'invalid_inventory'}))
        return 2
    try:
        report = probe_inventory(config, timeout=args.seconds, watch=True)
    except (NativeError, ProbeError) as exc:
        allowed = {'runtime_conflict', 'runtime_incompatible', 'runtime_missing',
                   'runtime_corrupt', 'dds_error', 'cannot_connect'}
        print(json.dumps({'status': str(exc) if str(exc) in allowed else 'dds_error'}))
        return 2
    result = summary(report)
    print(json.dumps(result))
    return 0 if result['status'] == 'matched' else 1


if __name__ == '__main__':
    raise SystemExit(main())

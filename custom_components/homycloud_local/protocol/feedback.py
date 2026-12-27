"""Confirm commands using fresh, directionally consistent evidence."""
import math


def same_value(actual, expected):
    if type(expected) is bool:
        return actual == ('true' if expected else 'false')
    if type(expected) in (int, float):
        try:
            value = float(actual)
            return math.isfinite(value) and abs(value-expected) < 1e-6
        except (ValueError, TypeError):
            return False
    return actual == expected


def _fresh(sample, issued_at, previous):
    if sample is None or sample.received_monotonic < issued_at:
        return False
    if sample.queried_at is not None and sample.queried_at < issued_at:
        return False
    if previous is not None and previous.timestamp is not None:
        return sample.timestamp is not None and sample.timestamp > previous.timestamp
    return True


def _position(sample):
    if sample is None:
        return None
    try:
        value = float(sample.value)
    except (ValueError, TypeError):
        return None
    return value if math.isfinite(value) and 0 <= value <= 100 else None


def confirmed(samples, key, expected, issued_at, baseline):
    current = samples.get(key)
    previous = baseline.get(key)
    fresh = _fresh(current, issued_at, previous)
    if key != 'percent_control':
        return fresh and same_value(current.value, expected)

    # Compare native positions. Inversion is already applied by the HA cover.
    start = _position(previous)
    now = _position(current) if fresh else None
    if start is None:
        direction = {99: 'open', 0: 'close'}.get(expected)
    elif start == expected:
        direction = None
    else:
        direction = 'open' if expected > start else 'close'

    motion = samples.get('control')
    new_motion = (_fresh(motion, issued_at, baseline.get('control'))
                  and motion.timestamp is not None and motion.value in ('open', 'close'))
    if new_motion and direction and motion.value != direction:
        return False
    if now == expected:
        return True
    if fresh and now is None:
        return False
    if start is not None and now is not None and now != start:
        return min(start, expected) <= now <= max(start, expected)
    # A long journey need only start. An unqualified "continue" has no direction.
    return bool(new_motion and motion.value == direction)

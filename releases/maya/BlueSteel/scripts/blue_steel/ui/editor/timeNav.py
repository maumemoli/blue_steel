"""Timeline navigation helpers for the Blue Steel editor.

The Primaries panel offers Previous Keyframe / Next Keyframe buttons that jump
the timeline to the neighbouring key of the face control. The decision of which
frame that is lives here, as a pure function, so it can be unit tested without
Maya or Qt.

Example:
    >>> from blue_steel.ui.editor import timeNav
    >>> timeNav.step_key_time([1.0, 12.0, 24.0], 5.0)
    12.0
    >>> timeNav.step_key_time([1.0, 12.0, 24.0], 24.0)
    1.0
"""

from __future__ import annotations

from typing import Iterable, Optional

#: Two frames closer than this are treated as the same time (sub-frame keys).
TIME_TOLERANCE = 1e-6


def step_key_time(
    key_times: Iterable[float],
    current_time: float,
    direction: int = 1,
) -> Optional[float]:
    """Return the neighbouring key time, wrapping around at the timeline ends.

    Parameters:
        key_times (Iterable[float]): The key times to navigate, unsorted and
            duplicated values are fine.
        current_time (float): The frame the timeline is on.
        direction (int): ``1`` (or any positive value) steps forward to the next
            key, ``-1`` (or any negative value) steps back to the previous one.

    Returns:
        Optional[float]: The time to jump to, or ``None`` when ``key_times`` is
            empty. When the current time is on the last key, stepping forward
            wraps to the first key (and the other way around). A single key
            always resolves to that key, so the caller can detect that it did
            not move.

    Example:
        >>> step_key_time([1.0, 5.0, 9.0], 5.0, -1)
        1.0
        >>> step_key_time([1.0, 5.0], 9.0, 1)
        1.0
    """
    times = sorted({float(key_time) for key_time in key_times or []})
    if not times:
        return None
    current = float(current_time)
    if direction >= 0:
        for key_time in times:
            if key_time > current + TIME_TOLERANCE:
                return key_time
        return times[0]
    for key_time in reversed(times):
        if key_time < current - TIME_TOLERANCE:
            return key_time
    return times[-1]

"""ETA model: how segment travel times are measured from GPS, and the model's feature contract.

Why segments: an ETA to any downstream stop is the sum of stop-to-stop travel times, so one
model of "how long will this bus take from stop k to stop k+1" answers every horizon. Each
training row is one bus actually traversing one segment, timed from its GPS trace.

Why interpolate: pings arrive every 10 simulated seconds, never exactly at a stop. The time a
bus passed a stop is interpolated between the two pings either side of the stop's distance
along the shape. Stops before the first ping or after the last one are not timed.

The API builds the same features at request time (api/app/eta.py); `FEATURES` is stored with
the model, and the API refuses a model whose feature list differs from its own.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import numpy.typing as npt

# Order matters: it is the column order of the training matrix and of the API's input.
FEATURES: list[str] = [
    "seg_length_m",
    "sched_s",
    "hour",
    "weekday",
    "seq_frac",
    "mid_lat",
    "mid_lon",
    "service_class_code",
    "entry_delay_s",
]

# Fixed codes so training and serving agree; unknown classes get -1.
SERVICE_CLASS_CODES: dict[str, int] = {
    "Ordinary": 0,
    "Ordinary Express": 1,
    "Express Vistara": 2,
    "Vajra": 3,
    "Vajra Vistara": 4,
    "Vayu Vajra": 5,
}

# Rows outside these bounds are GPS or matching artefacts, not travel times.
MIN_SEGMENT_M = 20.0
MAX_SEGMENT_S = 3600.0
MAX_SEGMENT_KMPH = 80.0


def service_class_code(service_class: str | None) -> int:
    """Stable integer code for a route's service class."""
    return SERVICE_CLASS_CODES.get(service_class or "", -1)


def stop_crossing_times(
    ping_dist_m: Sequence[float] | npt.NDArray[np.float64],
    ping_epoch_s: Sequence[float] | npt.NDArray[np.float64],
    stop_dist_m: Sequence[float] | npt.NDArray[np.float64],
) -> npt.NDArray[np.float64]:
    """Epoch seconds at which a bus passed each stop, NaN where the trace does not cover it.

    Pings must belong to one bus on one trip. GPS noise can make the distance along the shape
    step backwards by a few metres, so distance is made monotonic (running maximum) before
    interpolating; the first ping at each new maximum is the one that counts.
    """
    dist = np.asarray(ping_dist_m, dtype=float)
    t = np.asarray(ping_epoch_s, dtype=float)
    stops = np.asarray(stop_dist_m, dtype=float)
    out = np.full(stops.shape, np.nan)
    if dist.size < 2:
        return out
    order = np.argsort(t, kind="stable")
    dist, t = np.maximum.accumulate(dist[order]), t[order]
    # Keep the first ping at each distance: a bus waiting at a stop has many pings at one
    # distance, and the crossing is when it arrived, not when it left.
    keep = np.concatenate(([True], np.diff(dist) > 0))
    dist, t = dist[keep], t[keep]
    if dist.size < 2:
        return out
    covered = (stops >= dist[0]) & (stops <= dist[-1])
    out[covered] = np.interp(stops[covered], dist, t)
    return out


def valid_segment(length_m: float, travel_s: float) -> bool:
    """Whether a measured segment is plausible enough to train on."""
    if not (length_m >= MIN_SEGMENT_M and 0 < travel_s <= MAX_SEGMENT_S):
        return False
    return (length_m / travel_s) * 3.6 <= MAX_SEGMENT_KMPH

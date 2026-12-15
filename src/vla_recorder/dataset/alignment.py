"""Host-clock alignment of recorded sources, independent of training readiness."""

import numpy as np

from .vla_raw_schema import FixedRateTimeline


def alignment(arrays):
    ticks = arrays["timestamp_ns"]
    start = int(arrays["episode_start_monotonic_ns"])
    timeline = FixedRateTimeline(float(arrays["dataset_hz"]), start)
    expected = np.fromiter(
        (timeline.tick_ns(i) for i in range(len(ticks))), dtype=np.int64
    )
    if not np.array_equal(ticks, expected):
        raise ValueError("Dataset ticks differ from the fixed host timeline")
    limit = int(np.ceil(1e9 / float(arrays["dataset_hz"])))
    sources = []
    if arrays["robot_telemetry_present"]:
        sources.extend(
            [
                ("telemetry_publish", "telemetry", "telemetry"),
                ("arm_qcmd_source", "arm_qcmd", "arm_command"),
                ("arm_qpos_source", "arm_qpos", "arm_feedback"),
                ("hand_qcmd_source", "hand_qcmd", "hand_command"),
                ("hand_feedback_source", "hand_feedback", "hand_feedback"),
            ]
        )
    for role in ("head", "wrist"):
        if not arrays[role + "_camera_present"]:
            continue
        for suffix in ["_camera", "_depth"] if arrays["record_depth"] else ["_camera"]:
            name = role + suffix
            sources.append((name + "_host", name, name))
    stamps = []
    valid = ticks > start  # Tick zero has no guaranteed post-start history.
    for source, age, flag in sources:
        ts = arrays[source + "_timestamp_ns"]
        present = arrays[flag + "_valid"]
        delta = ticks - ts
        if np.any(
            present & ((ts < start) | (delta < 0) | (delta != arrays[age + "_age_ns"]))
        ):
            raise ValueError(f"Inconsistent host time or age for {source}")
        if source.endswith("_source") and np.any(
            present & (ts > arrays["telemetry_publish_timestamp_ns"])
        ):
            raise ValueError(f"{source} occurs after packet publication")
        valid &= present
        stamps.append(ts)
    if not stamps:
        raise ValueError("No enabled sources")
    span = np.max(stamps, axis=0) - np.min(stamps, axis=0)
    return {
        "sync_span_ns": np.where(valid, span, -1),
        "sync_valid": valid & (span <= limit),
        "sync_limit_ns": np.asarray(limit),
    }

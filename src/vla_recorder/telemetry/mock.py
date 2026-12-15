"""Local synthetic telemetry for bench tests only."""

import time

from vla_recorder.clock import now_ns as host_now_ns

from .teleop_telemetry import TeleopTelemetryPublisher


def synthetic_packet(number, stamp, hz):
    q = list([0.0] * 11)
    packet = {
        "publish_monotonic_ns": stamp,
        "publish_sequence": number,
        "telemetry_publish_hz_requested": hz,
        "tracking_valid": True,
        "avp_anchored": True,
        "motion_enabled": True,
        "estop_latched": False,
        "arm_q_goal_rad": list([0.0] * 6),
        "arm_qcmd_sent_rad": list([0.0] * 6),
        "arm_qcmd_sent_timestamp_ns": stamp,
        "arm_qcmd_sequence": number,
        "arm_command_valid": True,
        "arm_qpos_rad": list([0.0] * 6),
        "arm_qpos_timestamp_ns": stamp,
        "arm_feedback_sequence": number,
        "arm_feedback_valid": True,
        "controller_error": 0,
        "arm_status": 0,
        "sender_hz": hz,
        "hand_qcmd_retargeted_rad": q,
        "hand_qcmd_effective_canonical_rad": q,
        "hand_qcmd_sdk_deg": q,
        "hand_qcmd_timestamp_ns": stamp,
        "hand_command_sequence": number,
        "hand_command_valid": True,
        "hand_feedback_sdk_rad": q,
        "hand_feedback_modes": [7] * 11,
        "hand_feedback_timestamp_ns": stamp,
        "hand_feedback_sequence": number,
        "hand_feedback_valid": True,
        "hand_feedback_canonical_valid": False,
    }
    packet["capture_source"] = "synthetic"
    return packet


def main():
    publisher = TeleopTelemetryPublisher("127.0.0.1:5560")
    number = 0
    try:
        while True:
            number += 1
            if not publisher.publish(synthetic_packet(number, host_now_ns(), 100.0)):
                raise RuntimeError("Mock publisher failed")
            time.sleep(0.01)
    except KeyboardInterrupt:
        pass
    finally:
        publisher.close()

"""Explicit offline demo sources. No SDK, camera device or socket is opened."""

from __future__ import annotations

import threading
from collections import deque

import cv2
import numpy as np

from vla_recorder.cameras.realsense_camera import RealSenseFrame
from vla_recorder.clock import now_ns as host_now_ns


class DemoCamera:
    def __init__(self, role):
        self.role = role
        self.frames = deque(maxlen=120)
        self.lock = threading.Lock()
        self.capture_error_count = 0
        self.last_error = ""

    def update(self, number, stamp):
        image = np.full((480, 640, 3), (24, 35, 46), dtype=np.uint8)
        for x in range(0, 640, 40):
            cv2.line(image, (x, 0), (x, 480), (35, 49, 61), 1)
        for y in range(0, 480, 40):
            cv2.line(image, (0, y), (640, y), (35, 49, 61), 1)
        offset = int(35 * np.sin(number / 30))
        cv2.rectangle(
            image, (180 + offset, 180), (425 + offset, 330), (62, 150, 166), -1
        )
        cv2.rectangle(image, (200 + offset, 200), (405 + offset, 310), (33, 77, 93), 3)
        cv2.putText(
            image,
            "OFFLINE DEMO / " + self.role.upper(),
            (25, 45),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (220, 235, 240),
            1,
        )
        cv2.putText(
            image,
            f"frame {number:06d}",
            (25, 450),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (170, 190, 200),
            1,
        )
        frame = RealSenseFrame(
            self.role, stamp, number * 1000 / 30, number, image, None
        )
        with self.lock:
            self.frames.append(frame)

    @property
    def ready(self):
        with self.lock:
            return bool(
                self.frames
                and host_now_ns() - self.frames[-1].host_receive_monotonic_ns
                < 100_000_000
            )

    def latest_before(self, stamp):
        with self.lock:
            return next(
                (
                    f
                    for f in reversed(self.frames)
                    if f.host_receive_monotonic_ns <= stamp
                ),
                None,
            )

    def clear(self):
        with self.lock:
            self.frames.clear()

    def metadata(self):
        return {
            "model": "OFFLINE DEMO",
            "serial": self.role,
            "width": 640,
            "height": 480,
            "fps": 30,
            "color_intrinsics": np.eye(3),
            "color_format": "RGB8",
        }

    def start(self):
        pass

    def stop(self):
        pass


class DemoSources:
    def __init__(self):
        self.cameras = {role: DemoCamera(role) for role in ("head", "right_wrist")}
        self.packets = deque(maxlen=4096)
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self.number = 0
        self.arm_pose = [0.0] * 6
        self.hand_pose = [0.0] * 11
        self.thread = threading.Thread(
            target=self._run, name="offline-demo", daemon=True
        )

    def start(self):
        self._update()
        self.thread.start()

    def _update(self):
        self.number += 1
        stamp = host_now_ns()
        for camera in self.cameras.values():
            camera.update(self.number, stamp)
        from ..telemetry.mock import synthetic_packet

        packet = synthetic_packet(self.number, stamp, 30.0)
        # Only the offline generator knows the simulated canonical joint state.
        packet["hand_qpos_canonical_rad"] = [0.0] * 11
        packet["hand_feedback_canonical_valid"] = True
        with self.lock:
            self.packets.append(packet)

    def _run(self):
        while not self._stop.wait(1 / 30):
            self._update()

    def latest_before(self, stamp):
        with self.lock:
            return next(
                (
                    dict(p)
                    for p in reversed(self.packets)
                    if p["publish_monotonic_ns"] <= stamp
                ),
                None,
            )

    def latest(self):
        with self.lock:
            return dict(self.packets[-1]) if self.packets else None

    def is_alive(self):
        value = self.latest()
        return bool(
            value and host_now_ns() - value["publish_monotonic_ns"] < 500_000_000
        )

    @property
    def stats(self):
        return {
            "received_packets": self.number,
            "sequence_gap_count": 0,
            "invalid_packets": 0,
        }

    def clear(self):
        with self.lock:
            self.packets.clear()

    def stop(self):
        self._stop.set()
        self.thread.join(timeout=2)

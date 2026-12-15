"""Passive local recording station."""

import json
import math
import os
import shutil
import threading
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from vla_recorder.clock import now_ns as host_now_ns

from ..recording.episode_controller import EpisodeController, EpisodeState
from .preview import PreviewHub

ROOT = Path.cwd()


def json_safe(value):
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (tuple, list, deque)):
        return [json_safe(v) for v in value]
    if isinstance(value, np.generic):
        return json_safe(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


@dataclass
class StationConfig:
    head_serial: str = ""
    wrist_serial: str = ""
    output_dir: str = "recording/vla_raw"
    instruction: str = "Place the motor support bracket into the fixture."

    @classmethod
    def parse(cls, value):
        if not isinstance(value, dict) or value.keys() - cls.__annotations__.keys():
            raise ValueError("无效配置")
        if not all(isinstance(v, str) for v in value.values()):
            raise ValueError("无效配置")
        config = cls(**{k: v.strip() for k, v in value.items()})
        if not config.instruction or not config.output_dir:
            raise ValueError("请填写任务指令和保存目录")
        return config

    def output_path(self):
        return Path(self.output_dir).expanduser().resolve()


class Workstation:
    def __init__(self, config_path, *, demo=False):
        self.config_path = Path(config_path)
        self.demo = demo
        self.config = StationConfig(
            output_dir="recording/ui-demo/vla_raw" if demo else "recording/vla_raw"
        )
        if self.config_path.exists():
            self.config = StationConfig.parse(
                json.loads(self.config_path.read_text(encoding="utf8"))
            )
        self.controller = None
        self.telemetry = None
        self.cameras = {}
        self.preview = None
        self.message = "选择任务并准备设备"
        self.events = deque(maxlen=100)
        self.saved = deque(maxlen=100)
        self.saved_count = 0
        self._fps = {}
        self.operation_lock = threading.Lock()

    def event(self, message):
        self.message = message
        self.events.append(
            {
                "time": datetime.now().astimezone().isoformat(timespec="seconds"),
                "message": message,
            }
        )

    def configure(self, value):
        if self.controller:
            raise RuntimeError("请先关闭设备")
        config = StationConfig.parse(value)
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.config_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(config)), encoding="utf8")
        tmp.replace(self.config_path)
        self.config = config

    def start(self):
        if self.controller:
            raise RuntimeError("设备已启动")
        try:
            if self.demo:
                from .demo import DemoSources

                self.telemetry = DemoSources()
                self.cameras = self.telemetry.cameras
                self.telemetry.start()
            else:
                if (
                    not self.config.head_serial
                    or not self.config.wrist_serial
                    or self.config.head_serial == self.config.wrist_serial
                ):
                    raise ValueError("请填写两个不同的相机序列号")
                from vla_recorder.cameras.realsense_camera import RealSenseCamera
                from vla_recorder.telemetry.teleop_telemetry import (
                    TeleopTelemetrySubscriber,
                )

                self.telemetry = TeleopTelemetrySubscriber("127.0.0.1:5560")
                self.cameras = {
                    "head": RealSenseCamera(
                        role="head",
                        serial=self.config.head_serial,
                        expected_model="RealSense D455",
                        enable_depth=False,
                    ),
                    "right_wrist": RealSenseCamera(
                        role="right_wrist",
                        serial=self.config.wrist_serial,
                        expected_model="RealSense D405",
                        enable_depth=False,
                    ),
                }
                self.telemetry.start()
                for camera in self.cameras.values():
                    camera.start()
            self.controller = EpisodeController(
                output_dir=self.config.output_path(),
                hz=30,
                language_instruction=self.config.instruction,
                telemetry=self.telemetry,
                head_camera=self.cameras["head"],
                wrist_camera=self.cameras["right_wrist"],
                camera_modalities=("rgb",),
            )
            self.preview = PreviewHub(self.cameras)
            self.preview.start()

            self.event("等待本机遥测和相机画面")
        except Exception:
            self._close_sources()
            raise

    def begin(self, instruction):
        if not self.controller or self.controller.state is not EpisodeState.READY:
            raise RuntimeError("设备未就绪")
        if not isinstance(instruction, str) or not instruction.strip():
            raise ValueError("请填写任务指令")
        self.controller.language_instruction = instruction.strip()
        self.controller.turn_on()
        self.event("正在录制")

    def finish(self):
        if not self.controller:
            raise RuntimeError("设备未启动")
        report = self.controller.turn_off()
        self.event(f"检查结果 {report.quality}")

    def restart(self):
        if not self.controller:
            raise RuntimeError("设备未启动")
        self.controller.restart_recording()
        self.event("已丢弃上一片段并重录")

    def confirm(self, decision, *, dagger=False):
        if self.controller is None:
            raise RuntimeError("设备未启动")
        if decision not in ("y", "n", "reset"):
            raise ValueError("未知保存操作")
        if (
            decision == "y"
            and self.controller.validation_report
            and self.controller.validation_report.quality == "FAIL"
        ):
            raise RuntimeError("本条数据检查失败，请丢弃并重新采集")
        tags = (["failure_recovery"] if self.controller.failure_recovery else []) + (
            ["dagger"] if dagger else []
        )
        instruction = self.controller.frozen_instruction
        if self.controller.state is not EpisodeState.PENDING_CONFIRMATION:
            raise RuntimeError("没有待确认数据")
        if decision == "y" and self.demo:
            self.controller.candidate_arrays["capture_source"] = np.asarray(
                "offline_demo"
            )
            self.controller.candidate_arrays["dataset_status"] = np.asarray(
                "OFFLINE_DEMO_NOT_TRAINING"
            )
        result = self.controller.confirm(decision, is_dagger=bool(dagger))
        if result:
            self.saved_count += 1
            self.saved.appendleft(
                {
                    "id": result[0].stem,
                    "path": str(result[0]),
                    "demo": self.demo,
                    "instruction": instruction,
                    "tags": tags,
                }
            )
            self.event(f"已保存 {result[0].stem}")
        else:
            self.event("当前未保存片段已丢弃")

    def close(self):
        if self.controller and self.controller.state is not EpisodeState.READY:
            raise RuntimeError("请先结束录制并处理当前片段")
        self._close_sources()
        self.event("设备已关闭")

    def emergency_cleanup(self):
        try:
            if self.controller:
                self.controller.abort_pending()
        finally:
            self._close_sources()

    def _close_sources(self):
        if self.preview is not None:
            self.preview.close()
        for camera in self.cameras.values():
            try:
                camera.stop()
            except Exception:
                pass
        if self.telemetry is not None:
            self.telemetry.stop()

        self.controller = self.preview = self.telemetry = None
        self.cameras = {}
        self._fps = {}

    def snapshot(self):
        now = host_now_ns()
        # HTTP polling can overlap a completed save or a source shutdown.
        # Retain local references instead of re-reading fields after a guard.
        telemetry = self.telemetry
        controller = self.controller
        buffer = controller.buffer if controller else None
        writer = controller.media_writer if controller else None
        validation = controller.validation_report if controller else None
        cameras = {}
        problems = []
        for role, camera in self.cameras.items():
            frame = camera.latest_before(now)
            age = (now - frame.host_receive_monotonic_ns) / 1e6 if frame else None
            if frame:
                prior = self._fps.get(role)
                if prior is None:
                    self._fps[role] = (
                        frame.frame_number,
                        frame.host_receive_monotonic_ns,
                        None,
                    )
                elif frame.host_receive_monotonic_ns - prior[1] >= 250_000_000:
                    self._fps[role] = (
                        frame.frame_number,
                        frame.host_receive_monotonic_ns,
                        (frame.frame_number - prior[0])
                        * 1e9
                        / (frame.host_receive_monotonic_ns - prior[1]),
                    )
            cameras[role] = {
                "ready": bool(frame and age <= 100),
                "age_ms": age,
                "frame": frame.frame_number if frame else None,
                "fps": self._fps.get(role, (0, 0, None))[2],
                "error": camera.last_error,
                "errors": camera.capture_error_count,
            }
            if not cameras[role]["ready"]:
                problems.append(
                    ("头部" if role == "head" else "腕部") + "相机画面已过期或尚未到达"
                )
        packet = telemetry.latest() if telemetry is not None else None
        if packet and packet.get("controller_error") not in (None, 0):
            problems.append(f"机械臂控制器错误：{packet['controller_error']}")

        if telemetry and not telemetry.is_alive():
            problems.append("等待本机遥测 127.0.0.1:5560")
        if packet and packet.get("capture_source") == "synthetic":
            problems.append("模拟遥测 · 不用于训练")
        message = self.message
        if controller and controller.sampler and controller.sampler.error:
            problems.append(controller.sampler.error)
        report = asdict(validation) if validation else None
        frames = len(buffer) if buffer is not None else 0
        return json_safe(
            {
                "demo": self.demo,
                "message": message,
                "problems": problems,
                "config": asdict(self.config),
                "cameras": cameras,
                "telemetry_alive": bool(telemetry and telemetry.is_alive()),
                "recording_state": controller.state.value if controller else "STOPPED",
                "episode_index": controller.next_episode_index if controller else None,
                "instruction": controller.frozen_instruction if controller else None,
                "frames": frames,
                "duration_s": frames / 30,
                "failure_recovery": bool(controller and controller.failure_recovery),
                "reference_updated_ns": self.reference_path.stat().st_mtime_ns
                if self.reference_path.exists()
                else None,
                "writer_backlog": writer.backlog if writer else 0,
                "writer_errors": writer.error_count if writer else 0,
                "writer_drops": writer.drop_count if writer else 0,
                "quality": report,
                "training_ready": False,
                "disk_free_gb": round(shutil.disk_usage(ROOT).free / 1e9, 1),
                "saved": list(self.saved),
                "events": list(self.events),
                "saved_count": self.saved_count,
            }
        )

    def media_path(self, episode, role, index):
        if role not in ("head", "right_wrist") or not 0 <= index <= 999999:
            raise ValueError("无效媒体索引")
        if episode == "pending":
            if (
                self.controller is None
                or self.controller.state is not EpisodeState.PENDING_CONFIRMATION
            ):
                raise FileNotFoundError("没有待确认数据")
            root = self.controller.pending_dir
            if root is None:
                raise FileNotFoundError("候选片段已处理")
        elif (
            len(episode) == 14
            and episode.startswith("episode_")
            and episode[8:].isdigit()
        ):
            root = self.config.output_path() / f"{episode}_media"
        else:
            raise ValueError("无效 episode")
        path = root / role / "rgb" / f"{index:06d}.jpg"
        if not path.is_file():
            raise FileNotFoundError("该帧不存在")
        return path

    @property
    def reference_path(self):
        return self.config_path.with_name(self.config_path.stem + "-head-reference.jpg")

    def capture_reference(self):
        if self.controller is None or self.controller.state is not EpisodeState.READY:
            raise RuntimeError("请在开始录制前设置参考画面")
        camera = self.cameras["head"]
        if not camera.ready:
            raise RuntimeError("头部相机画面已过期")
        import cv2

        frame = camera.latest_before(host_now_ns())
        ok, jpeg = cv2.imencode(
            ".jpg",
            cv2.cvtColor(frame.color_rgb, cv2.COLOR_RGB2BGR),
            [cv2.IMWRITE_JPEG_QUALITY, 97],
        )
        if not ok:
            raise RuntimeError("参考图编码失败")
        self.reference_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.reference_path.with_suffix(".tmp")
        temporary.write_bytes(jpeg.tobytes())
        os.replace(temporary, self.reference_path)
        self.event("头部初始参考画面已保存，仅用于网页叠加")

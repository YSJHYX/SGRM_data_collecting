"""独立 30 Hz Arm-Hand + RealSense raw VLA recorder 入口。

Production 默认仍为 D455 + D405；head-only 仅用于正式 bring-up。
"""

from __future__ import annotations

import argparse
import os
import select
import sys
from pathlib import Path

if os.name != "nt":
    import termios
    import tty

from vla_recorder.cameras.realsense_camera import RealSenseCamera
from vla_recorder.dataset.vla_raw_schema import (
    DEFAULT_CAMERA_MODALITIES,
    DEFAULT_REQUIRED_CAMERAS,
    FreshnessThresholds,
    parse_camera_modalities,
    parse_required_cameras,
)
from vla_recorder.dataset.vla_raw_validator import format_report
from vla_recorder.recording.episode_controller import (
    EpisodeController,
    EpisodeState,
)
from vla_recorder.telemetry.teleop_telemetry import (
    NullTelemetrySubscriber,
    TeleopTelemetrySubscriber,
)

DEFAULT_LANGUAGE_INSTRUCTION = ""


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="以 30 Hz 录制机械臂、灵巧手和 RealSense 相机的原始数据"
    )
    parser.add_argument(
        "--telemetry",
        default="127.0.0.1:5560",
        help="本机地址和端口，默认 127.0.0.1:5560。仅测试相机时填 optional",
    )
    parser.add_argument(
        "--required-cameras",
        type=parse_required_cameras,
        default=DEFAULT_REQUIRED_CAMERAS,
        help="正式支持 head 或 head,right_wrist（默认双相机）",
    )
    parser.add_argument(
        "--camera-modalities",
        type=parse_camera_modalities,
        default=DEFAULT_CAMERA_MODALITIES,
        help="支持 rgb 或 rgb,depth（默认 D455/D405 均只录制 RGB）",
    )
    parser.add_argument("--head-serial", required=True, help="头部 D455 序列号")
    parser.add_argument(
        "--wrist-serial",
        default=None,
        help="腕部 D405 序列号，双相机模式必填",
    )
    parser.add_argument(
        "--instruction", "--language-instruction", default=None, help="本条任务指令"
    )
    parser.add_argument(
        "--output-dir", default="recording/vla_raw", help="原始数据保存目录"
    )
    parser.add_argument("--hz", type=float, default=30.0, help="采样频率，单位为 Hz")
    parser.add_argument("--width", type=int, default=640, help="图像宽度，单位为像素")
    parser.add_argument("--height", type=int, default=480, help="图像高度，单位为像素")
    parser.add_argument("--camera-fps", type=int, default=30, help="相机帧率")
    parser.add_argument(
        "--max-arm-command-age-ms",
        type=float,
        default=100.0,
        help="机械臂指令允许的最大时延，单位为毫秒",
    )
    parser.add_argument(
        "--max-arm-feedback-age-ms",
        type=float,
        default=100.0,
        help="机械臂反馈允许的最大时延，单位为毫秒",
    )
    parser.add_argument(
        "--max-hand-command-age-ms",
        type=float,
        default=100.0,
        help="灵巧手指令允许的最大时延，单位为毫秒",
    )
    parser.add_argument(
        "--max-hand-feedback-age-ms",
        type=float,
        default=100.0,
        help="灵巧手反馈允许的最大时延，单位为毫秒",
    )
    parser.add_argument(
        "--max-camera-age-ms",
        type=float,
        default=100.0,
        help="相机画面允许的最大时延，单位为毫秒",
    )
    parser.add_argument(
        "--max-telemetry-age-ms",
        type=float,
        default=100.0,
        help="遥测数据允许的最大时延，单位为毫秒",
    )
    parser.add_argument(
        "--writer-queue-size", type=int, default=180, help="图像写入队列容量"
    )
    return parser


def _instruction(args) -> str:
    value = args.instruction
    if value is None:
        value = DEFAULT_LANGUAGE_INSTRUCTION
    if not str(value).strip():
        value = input("任务指令: ")
    value = str(value).strip()
    if not value:
        raise ValueError("任务指令 不能为空")
    return value


def _thresholds(args) -> FreshnessThresholds:
    ms = lambda value: int(float(value) * 1_000_000)
    return FreshnessThresholds(
        max_arm_command_age_ns=ms(args.max_arm_command_age_ms),
        max_arm_feedback_age_ns=ms(args.max_arm_feedback_age_ms),
        max_hand_command_age_ns=ms(args.max_hand_command_age_ms),
        max_hand_feedback_age_ns=ms(args.max_hand_feedback_age_ms),
        max_camera_age_ns=ms(args.max_camera_age_ms),
        max_telemetry_age_ns=ms(args.max_telemetry_age_ms),
    )


def create_runtime_sources(
    args,
    *,
    camera_factory=RealSenseCamera,
    subscriber_factory=TeleopTelemetrySubscriber,
):
    """按显式 role 配置创建 source；disabled wrist 不会被实例化。"""
    roles = parse_required_cameras(args.required_cameras)
    modalities = parse_camera_modalities(args.camera_modalities)
    if "right_wrist" in roles and not str(args.wrist_serial or "").strip():
        raise ValueError("--required-cameras head,right_wrist 要求 --wrist-serial")
    telemetry_required = str(args.telemetry).strip().lower() != "optional"
    telemetry = (
        subscriber_factory(args.telemetry)
        if telemetry_required
        else NullTelemetrySubscriber()
    )
    common = {
        "width": args.width,
        "height": args.height,
        "fps": args.camera_fps,
        "enable_depth": "depth" in modalities,
    }
    head = camera_factory(
        role="head",
        serial=args.head_serial,
        expected_model="RealSense D455",
        **common,
    )
    wrist = (
        camera_factory(
            role="right_wrist",
            serial=args.wrist_serial,
            expected_model="RealSense D405",
            **common,
        )
        if "right_wrist" in roles
        else None
    )
    return telemetry, head, wrist, roles, telemetry_required


def _read_recording_command(controller: EpisodeController, prompt: str) -> str:
    """Read Off as a line; I/i discards and restarts only an active recording."""
    if controller.state is not EpisodeState.RECORDING:
        raise RuntimeError("I 仅在输入 On、进入 RECORDING 后可用")
    if os.name == "nt" and not sys.stdin.isatty():
        return input(prompt)
    fd = sys.stdin.fileno()
    saved_tty = (
        termios.tcgetattr(fd) if os.name != "nt" and sys.stdin.isatty() else None
    )
    command = bytearray()
    print(prompt, end="", flush=True)
    try:
        if saved_tty is not None:
            tty.setcbreak(fd)
        while True:
            if os.name == "nt":
                import msvcrt

                key = msvcrt.getch()
                if key == b"\x03":
                    raise KeyboardInterrupt
            else:
                readable, _, _ = select.select([fd], [], [], 0.05)
                if not readable:
                    continue
                key = os.read(fd, 1)
            if not key or key == b"\x04":
                raise EOFError("recorder input closed")
            if key in (b"I", b"i"):
                try:
                    index = controller.restart_recording()
                except Exception:
                    print(
                        "\n[RECORDING RESTART FAILED] 重录失败，停止 Recorder；请检查错误。"
                    )
                    raise
                command.clear()
                print(
                    "\n[RECORDING RESTARTED] 已丢弃本次旧片段；"
                    "新片段标签：失败后恢复的数据 (failure_recovery)；"
                    f"候选编号为 {index}; "
                    f"start_timestamp_ns={controller.episode_start_monotonic_ns}"
                )
                print(prompt, end="", flush=True)
                continue
            if key in (b"\x7f", b"\x08"):
                if command:
                    command.pop()
                continue
            if key in (b"\r", b"\n"):
                return command.decode("utf-8", errors="replace").strip()
            command.extend(key)
    finally:
        if saved_tty is not None:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved_tty)


def _read_dagger_choice() -> bool:
    while True:
        choice = (
            input("该条数据是否为 DAgger 数据？[d/D=是，Enter/N=否]: ").strip().lower()
        )
        if choice == "d":
            return True
        if choice in ("", "n"):
            return False
        print("请输入 d/D 标记 DAgger 数据，或按 Enter/N 保存为非 DAgger 数据。")


def main() -> None:
    args = build_arg_parser().parse_args()
    (
        telemetry,
        head,
        wrist,
        required_cameras,
        telemetry_required,
    ) = create_runtime_sources(args)
    instruction = _instruction(args)
    controller = None
    try:
        telemetry.start()
        head.start()
        if wrist is not None:
            wrist.start()
        controller = EpisodeController(
            output_dir=Path(args.output_dir),
            hz=args.hz,
            language_instruction=instruction,
            telemetry=telemetry,
            head_camera=head,
            wrist_camera=wrist,
            required_cameras=required_cameras,
            camera_modalities=args.camera_modalities,
            telemetry_required=telemetry_required,
            thresholds=_thresholds(args),
            writer_queue_size=args.writer_queue_size,
        )
        print("头部 D455 已就绪")
        print(f"录制内容为 {','.join(args.camera_modalities)}")
        print(
            "腕部 D405 已就绪"
            if wrist is not None
            else "腕部 D405 已停用，仅测试头部相机"
        )
        print(
            "等待机器人遥测，输入 On 时将检查连接"
            if telemetry_required
            else "仅测试相机，不接收机器人遥测"
        )
        if wrist is not None:
            print("两路相机按主机单调时钟进行软件对齐")
        print("录制器已就绪")
        print(
            "录制中短按 I/i：直接丢弃当前未保存片段并重录（无需回车）；Off：结束录制。"
        )
        while True:
            if controller.state is EpisodeState.PENDING_CONFIRMATION:
                prompt = "保存本条？[Y 保存 / N 丢弃 / Reset 丢弃并清空缓存] "
            elif controller.state is EpisodeState.RECORDING:
                prompt = "录制中（输入 Off 结束） "
            else:
                prompt = "已就绪（输入 On 开始） "
            command = (
                _read_recording_command(controller, prompt)
                if controller.state is EpisodeState.RECORDING
                else input(prompt).strip()
            )
            try:
                if (
                    controller.state is EpisodeState.PENDING_CONFIRMATION
                    and command.lower() == "y"
                ):
                    result = controller.handle_input(
                        command, is_dagger=_read_dagger_choice()
                    )
                else:
                    result = controller.handle_input(command)
                if (
                    command.lower() == "on"
                    and controller.state is EpisodeState.RECORDING
                ):
                    print("正在录制")
                    print(f"候选编号为 {result}")
                    print(f"已锁定任务指令 {controller.frozen_instruction}")
                elif (
                    command.lower() == "off"
                    and controller.state is EpisodeState.PENDING_CONFIRMATION
                ):
                    print(format_report(result))
                elif command.lower() == "y" and result is not None:
                    print(f"原始数据已保存至 {result[0]}")
                    print(f"图像已保存至 {result[1]}")
                    print(f"下一条编号为 {controller.next_episode_index}")
                elif (
                    command.lower() in ("n", "reset")
                    and controller.state is EpisodeState.READY
                ):
                    print("已丢弃本条，正式编号保持不变")
                    if command.lower() == "reset":
                        print("已清空缓存、计时和校验状态，相机继续运行")
                elif result is None:
                    print(f"当前状态 {controller.state.value} 忽略输入: {command!r}")
            except (RuntimeError, ValueError, OSError) as exc:
                print(f"拒绝操作: {exc}")
    except KeyboardInterrupt:
        print("\n录制中断，将丢弃未保存的片段。")
    finally:
        if controller is not None and controller.state is not EpisodeState.READY:
            controller.abort_pending()
        if wrist is not None:
            wrist.stop()
        head.stop()
        telemetry.stop()


if __name__ == "__main__":
    main()

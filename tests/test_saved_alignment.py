"""Exercise the real asynchronous media writer with deterministic delayed ticks."""

import cv2
import numpy as np
import pytest
from test_vla_raw_recorder import _controller, _frame, _packet

from vla_recorder.dataset.alignment import alignment
from vla_recorder.recording.synchronized_sampler import SynchronizedSampler


def test_saved_row_alignment(tmp_path, monkeypatch):
    # Drive the sampler manually so scheduling jitter cannot change the scenario.
    monkeypatch.setattr(SynchronizedSampler, "start", lambda self, **kw: None)
    controller, telemetry, head, wrist = _controller(
        tmp_path, camera_modalities=("rgb", "depth")
    )
    controller.turn_on()
    sampler = controller.sampler
    tick = sampler.timeline.tick_ns
    for i in range(1, 6):
        stamp = tick(i) - 1_000_000
        packet = _packet(stamp, sequence=i)
        packet["arm_qcmd_sent_rad"] = [i] * 6
        packet["arm_qpos_rad"] = [100 + i] * 6
        telemetry.packets.append(packet)
        head.frames.append(_frame("head", stamp - 3_000_000, 10 + i))
        if i != 3:
            wrist.frames.append(_frame("right_wrist", stamp - 7_000_000, 50 + i))
    for i in range(1, 5):
        sampler.sample_tick(i, tick(i), tick(i + 1) + 2_000_000)
    report = controller.turn_off()
    assert report.quality == "WARN", report
    path, media = controller.confirm("y")
    with np.load(path, allow_pickle=False) as data:
        assert data["sync_valid"].tolist() == [False, True, True, False, True]
        assert data["timestamp_ns"].tolist() == [tick(i) for i in range(5)]
        assert data["telemetry_publish_sequence"][1:].tolist() == [1, 2, 3, 4]
        for i in range(1, 5):
            assert np.all(data["robot_qcmd_17d_rad"][i, :6] == i)
            assert np.all(data["arm_qpos_rad"][i] == 100 + i)
            for role, prefix, number in (
                ("head", "head", 10 + i),
                ("right_wrist", "wrist", 50 + (2 if i == 3 else i)),
            ):
                assert data[prefix + "_camera_frame_number"][i] == number
                for mod, suffix in (("rgb", "jpg"), ("depth", "png")):
                    idx = data[prefix + "_" + mod + "_frame_index"][i]
                    assert idx == i
                    frame = cv2.imread(
                        str(media / role / mod / f"{idx:06d}.{suffix}"),
                        cv2.IMREAD_UNCHANGED,
                    )
                    assert np.all(frame == number)
        from vla_recorder.dataset.build_curated_episode import _reason_mask
        from vla_recorder.dataset.vla_curated_schema import INVALID_REASON_BITS

        rows = dict(data)
        reasons = _reason_mask(rows, wrist_enabled=True, media_root=media)
        assert (
            (reasons & INVALID_REASON_BITS["SOURCE_ALIGNMENT_INVALID"]) != 0
        ).tolist() == [True, False, True, True]
        rows["arm_qpos_age_ns"][2] += 1
        with pytest.raises(ValueError, match="arm_qpos"):
            alignment(rows)


def test_no_common_tick_cannot_be_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(SynchronizedSampler, "start", lambda self, **kw: None)
    controller, telemetry, head, wrist = _controller(tmp_path)
    controller.turn_on()
    sampler = controller.sampler
    tick = sampler.timeline.tick_ns
    for i in range(1, 4):
        stamp = tick(i) - 1000
        telemetry.packets.append(_packet(stamp, sequence=i))
        head.frames.append(_frame("head", stamp, 10 + i))
        if i == 2:
            wrist.frames.append(_frame("right_wrist", stamp - 50_000_000, 20))
        sampler.sample_tick(i, tick(i), tick(i) + 100)
    report = controller.turn_off()
    assert "No synchronized samples" in str(report.errors)
    with pytest.raises(RuntimeError):
        controller.confirm("y")
    controller.confirm("n")
    assert not list(tmp_path.glob("episode*"))


def test_equal_publish_time_uses_latest_sequence():
    from vla_recorder.telemetry.teleop_telemetry import TeleopTelemetrySubscriber

    subscriber = TeleopTelemetrySubscriber("127.0.0.1:5560")
    subscriber._ring.extend([_packet(1000, sequence=i) for i in (1, 3, 2)])
    assert subscriber.latest_before(1000)["publish_sequence"] == 3
    assert subscriber.latest_before(999) is None


@pytest.mark.parametrize("failure", ["writer", "sampler"])
def test_background_failure_blocks_save(tmp_path, monkeypatch, failure):
    import time
    from vla_recorder.recording.vla_raw_writer import BoundedMediaWriter

    def fail(*args, **kwargs):
        raise RuntimeError("injected failure")

    if failure == "writer":
        monkeypatch.setattr(BoundedMediaWriter, "_write_frame", fail)
    else:
        monkeypatch.setattr(SynchronizedSampler, "_sample_loop", fail)
    controller, *_ = _controller(tmp_path)
    controller.turn_on()
    time.sleep(0.08)
    report = controller.turn_off()
    assert report.quality == "FAIL"
    assert "injected failure" in str(report.errors)
    with pytest.raises(RuntimeError):
        controller.confirm("y")
    controller.confirm("n")

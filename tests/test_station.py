import re
import time

import numpy as np
import pytest

from vla_recorder.telemetry.teleop_telemetry import parse_endpoint
from vla_recorder.web_ui.app import create_app
from vla_recorder.web_ui.runtime import Workstation


def test_same_machine():
    with pytest.raises(ValueError):
        parse_endpoint("192.168.0.1:5560")


def test_demo(tmp_path):
    station = Workstation(tmp_path / "demo.json", demo=True)
    client = create_app(station).test_client()
    html = client.get("/").text
    token = re.search('workbench-token" content="([^"]+)', html)[1]

    def action(name, **kw):
        response = client.post(
            "/api/action",
            json=dict(action=name, **kw),
            headers={"X-Workbench-Token": token},
        )
        assert response.status_code == 200, response.json
        return response.json

    assert client.post("/api/action", json={"action": "start"}).status_code == 403
    action("configure", config={"output_dir": str(tmp_path)})
    try:
        action("start")
        action("begin", instruction="pick")
        time.sleep(0.25)
        action("restart")
        time.sleep(0.45)
        result = action("finish")
        assert result["quality"]["quality"] != "FAIL", result["quality"]
        assert client.get("/api/media/pending/head/1.jpg").status_code == 200
        saved = action("confirm", decision="y", dagger=True)["saved"][0]
        assert saved["tags"] == ["failure_recovery", "dagger"]
        with np.load(saved["path"], allow_pickle=False) as data:
            assert data["robot_qcmd_17d_rad"].shape[1] == 17
            assert data["capture_source"] == "offline_demo"
        from vla_recorder.dataset.build_curated_episode import build_curated_episode
        import json

        result = build_curated_episode(saved["path"], tmp_path / "curated")
        assert result.written, result.report
        meta = json.loads(
            (result.episode_dir / "metadata.json").read_text(encoding="utf8")
        )
        assert meta["capture_source"] == "offline_demo"
        assert not meta["training_ready"]
        action("close")
    finally:
        station.emergency_cleanup()

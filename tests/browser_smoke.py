"""Run manually with Playwright and Edge installed."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

from vla_recorder.web_ui.app import create_app
from vla_recorder.web_ui.runtime import Workstation


def main():
    with TemporaryDirectory() as folder, sync_playwright() as p:
        station = Workstation(Path(folder) / "station.json", demo=True)
        station.config.output_dir = folder
        server = make_server("127.0.0.1", 0, create_app(station), threaded=True)
        Thread(target=server.serve_forever, daemon=True).start()
        errors = []
        try:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(4500)
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            page.click("#start")
            page.click("#begin")
            page.wait_for_timeout(700)
            page.click("#finish")
            page.click("#save")
            page.wait_for_selector(".history-row")
            page.click("#close")
            assert not errors, errors
            assert list(Path(folder).glob("episode_*.npz"))
            browser.close()
        finally:
            print("Page errors", errors[:3])
            server.shutdown()
            station.emergency_cleanup()


if __name__ == "__main__":
    main()

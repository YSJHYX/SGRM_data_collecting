# Hardware checkout

1. Use the same OS and Python version for both processes. Never mix a native host with a VM or WSL guest. Verify with python -c "import time; print(time.get_clock_info('monotonic'))" on both sides. On this Windows host Python 3.12 used GetTickCount64 (15.625 ms resolution) and 3.13 used QueryPerformanceCounter (100 ns resolution). Resolution alone does not establish accuracy.
2. Stop any demo publisher. Keep the original recording dashboard closed so it does not own cameras or the UDP port. Run the separate teleoperation process with --telemetry-publish 127.0.0.1:5560 --telemetry-publish-hz 100.
3. Launch vla-web, enter distinct D455 and D405 serials and select a writable directory. Prepare devices. Check live images and UDP status.
4. Record ten seconds. Review both streams, quality and synchronization ratio, then discard. Repeat and save. Only the saved episode should consume an index.
5. Run vla-inspect on the NPZ. Check camera ages, sequence gaps, writer errors and synchronization metrics. For physical timing, place a common flashing source in both fields of view, log its transitions on the same clock, and compare image changes to the event log. Repeat under load. Report latency and spread separately for each camera. Host timestamps alone cannot verify exposure alignment.
6. With an idle test publisher, stop publishing and check that stale status prevents starting. Reconnect and verify restart and reset. Close devices and reopen.

Stopping capture never stops robot motion. Use the separate robot interface for all robot operations.

# VLA Recorder

Passive RM65 + SG100 recording for a single workstation. Extracted from
[AVP-SG100 Biyi](https://github.com/YSJHYX/AVP-SG100/tree/ea42ab6f4785b30dc5874deb4af66fea0b332f03)
under the included MIT license. No robot SDK, simulator or original checkout is required.

## Install and try

Use Python 3.10+ in a fresh virtual environment. On Windows prefer 3.13 for
both publisher and recorder when the device SDKs support it. Activate the environment and run

    python -m pip install -e ".[web,dev]"
    vla-web --demo

Open http://127.0.0.1:8090 and click 准备设备, 开始录制, 结束本条, then 保存本条.
Demo mode generates both streams and telemetry internally. Demo episodes go to
recording/ui-demo/vla_raw/ by default and carry an offline marker. Demo mode supplies synthetic canonical hand feedback so you can test curation. Live recordings require valid canonical feedback from the publisher for training transitions. If it is missing, vla-curate rejects empty output by default. Use --allow-empty for a diagnostic report.

## Real capture

    python -m pip install -e ".[camera,web]"
    vla-web

Use a platform with pyrealsense2 support. See [hardware checkout](docs/hardware.md).
Alternatively, replace both serial placeholders and run the terminal recorder

    vla-record --head-serial D455_SERIAL --wrist-serial D405_SERIAL --language-instruction "Pick up the object"

For a single-camera check use --required-cameras head --telemetry optional.
Add --camera-modalities rgb,depth for CLI depth capture. The dashboard records RGB.

Preparing devices (准备设备) 不是录制开始. On starts recording. During capture,
I discards and restarts the current attempt as failure recovery. Off stops and
validates. Y saves, N discards, Reset discards and clears buffers. Failed episodes
cannot be saved. DAgger is an optional annotation. Reserved robot controls
C/A/D/E are outside this app. Closing capture never stops robot motion.
Numerical rows stay in memory until confirmation. A crash may leave pending
media without a usable NPZ. Use one recorder per output directory.

## Data flow

    vla-inspect recording/vla_raw/episode_000000.npz
    vla-curate recording/vla_raw/episode_000000.npz
    vla-inspect recording/vla_curated/episode_000000

Keep each NPZ beside its matching episode_XXXXXX_media directory.
Curation segments valid causal transitions and writes trajectory.npz,
metadata.json, media and cleaning_report.json. RAW is NOT TRAINING READY.
A valid capture can yield zero accepted transitions. Inspect the readiness blockers.
The downstream pi05 ADAPTER is NOT IMPLEMENTED YET. Model-ready files in
datasets/pi05_ahfe/ are NOT GENERATED YET by this project.

## Synchronization

UDP JSON v1 on 127.0.0.1:5560. Only loopback endpoints are supported.
The publisher stamps schema_version, publish_sequence and publish_monotonic_ns.
See [packet example](src/vla_recorder/telemetry/mock.py) for field names and units.
Run vla-mock-publisher only with no other publisher. It sends synthetic robot
packets and supplies no images.

Each 30 Hz tick selects the latest buffered publication and each latest host-received
camera frame at or before the tick. The default age limit is 100 ms. Pre-start
samples are invalid. Device clocks are diagnostic. The 100 Hz CONFIGURED RATE
can differ from the OBSERVED RATE. The full native sequence is NOT EXACTLY RECOVERABLE
from a 30 Hz episode.

**Use sync_valid when reading new RAW v4 files.** Each row maps to its own
zero-padded image filenames even if the underlying frame repeats. sync_span_ns
is the latest minus earliest host timestamp across enabled cameras, depth if
requested, telemetry publication, arm/hand commands and feedback when present.
It is -1 when a source is invalid. sync_valid requires valid sources and a span
no greater than sync_limit_ns (one period, 33,333,334 ns at 30 Hz). This checks
host timing only. It does not certify simultaneous exposures or canonical hand feedback.
The reported ratio excludes tick zero. Episodes with no synchronized rows fail.
RAW keeps invalid rows for diagnostics. Curation requires both endpoints to pass
and retains the original causality and validity checks. Older recordings without
the new fields keep their existing validation behavior.

Arm slice: [0:6]
Hand slice: [6:17]

    0 rm65_joint1
    1 rm65_joint2
    2 rm65_joint3
    3 rm65_joint4
    4 rm65_joint5
    5 rm65_joint6
    6 thumb_j1
    7 thumb_j2
    8 thumb_j3
    9 index_j1
    10 index_j2
    11 index_j3
    12 middle_j1
    13 middle_j2
    14 little_j1
    15 little_j2
    16 little_j3

## Software checks

Run python -m pytest with web and dev extras. For the optional Edge smoke
test install Playwright and run python tests/browser_smoke.py.

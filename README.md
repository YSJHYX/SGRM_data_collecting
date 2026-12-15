# VLA Recorder · RM65 与 SG100 数据录制

在同一台电脑上，以 **30 Hz** 录制机械臂、灵巧手和头部、腕部两路相机的数据。录制器通过 UDP 接收遥测，独立于遥操程序运行，无需安装机器人 SDK、仿真器或原项目。

**首次使用建议先跑离线演示。** 接入真机前，请按[硬件与同步验收指南](docs/hardware.md)核对时钟和相机。停止录制不会停止机器人运动。

## 离线演示

在仓库根目录打开终端。使用 Python 3.10 或更高版本，以下命令以 Windows PowerShell 为例。

~~~powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[web]"
vla-web --demo
~~~

Linux 下将激活命令换成 `source .venv/bin/activate`。打开[录制工作台](http://127.0.0.1:8090)，依次点击 **准备设备 → 开始录制 → 结束本条 → 保存本条**。结束后可先回放两路画面，查看同步率和最大时间差。

演示数据默认写入 `recording/ui-demo/vla_raw/`，带有 `offline_demo` 标记。图像、遥测和标准关节坐标下的手部反馈均由程序模拟，可用于验证录制和清洗流程。

## 真机采集

先启动独立的遥操程序，将遥测发送到本机 `127.0.0.1:5560`。确认系统支持 `pyrealsense2`，再运行以下命令。

~~~shell
python -m pip install -e ".[camera,web]"
vla-web
~~~

在工作台填写 D455 和 D405 的序列号、保存目录和任务指令。点击**准备设备**只会打开相机并监听遥测，此时尚未开始录制。网页默认录制 RGB。需要深度图时请使用命令行，将示例中的序列号替换为实际值。

~~~shell
vla-record --head-serial D455_SERIAL --wrist-serial D405_SERIAL --camera-modalities rgb,depth --language-instruction "拿起物体"
~~~

只检查头部相机时可运行 `vla-record --head-serial D455_SERIAL --required-cameras head --telemetry optional`。

| 命令 | 操作 |
| --- | --- |
| `On` | 开始录制并锁定本条任务指令 |
| `I` | 录制中立即丢弃当前片段并重录，新片段标记为失败恢复 |
| `Off` | 停止采样，等待图像写入完成并校验 |
| `Y` | 确认保存，可添加 DAgger 标记。校验失败时禁止保存 |
| `N` | 丢弃片段，不占用正式编号 |
| `Reset` | 丢弃片段并清空数据缓存 |

遥操程序的保留按键 `C/A/D/E` 不在录制器中生效。每个输出目录只供一个录制进程使用。确认保存前，数值数据仍在内存中，程序意外退出可能只留下临时图像。

## 如何判断数据是否同步

录制器仅支持本机回环地址。发送端使用 UDP JSON v1，写入 `schema_version`、`publish_sequence` 和 `publish_monotonic_ns`。字段和单位见[遥测数据包示例](src/vla_recorder/telemetry/mock.py)。单独测试 UDP 时可运行 `vla-mock-publisher`，它只发送模拟遥测。请先关闭其他发送端。

每个采样时刻，录制器从缓存中选取时间戳不晚于该时刻的最新遥测包和各路相机帧。相机使用主机收到帧的时间，设备时间戳用于诊断。默认时效上限为 100 毫秒。录制开始前的数据标为无效。遥测的配置频率通常为 100 Hz，实际观测频率可能不同。仅凭 30 Hz 记录无法完整还原原始数据流。

**读取本项目新录制的 RAW v4 文件时，请先检查每行的 `sync_valid`。**

| 字段 | 含义 |
| --- | --- |
| `timestamp_ns` | 主机单调时钟上的计划采样时刻，单位为纳秒 |
| `sync_span_ns` | 所有启用数据源中最晚与最早时间戳之差。任一来源无效时为 −1 |
| `sync_limit_ns` | 允许的最大时间差，为一个采样周期。30 Hz 下为 33,333,334 纳秒 |
| `sync_valid` | 各来源均有效且时间差未超过阈值时为真。第 0 行始终无效 |

时间差涵盖启用的 RGB、深度图和接入的机器人遥测，包括发布时间、臂手指令与反馈时间。即使相邻行复用了同一帧，每行仍按自己的编号保存图像。**主机时间对齐不能证明两台相机同时曝光**，也不能证明手部反馈已正确映射到标准关节坐标。

同步率不计第 0 行。整条记录没有同步有效行时禁止保存。原始数据保留无效行供排查，清洗时要求每个状态转移的起点和终点都同步有效，并继续检查因果顺序。没有新增同步字段的旧文件沿用原校验规则。

## 检查与清洗

以下示例使用真机默认路径。处理演示数据时，请将输入路径改为 `recording/ui-demo/vla_raw/` 下的实际文件。

~~~shell
vla-inspect recording/vla_raw/episode_000000.npz
vla-curate recording/vla_raw/episode_000000.npz
vla-inspect recording/vla_curated/episode_000000
~~~

移动原始数据时请将同编号的 `.npz` 文件和 `episode_XXXXXX_media/` 目录放在一起。清洗程序将有效状态转移划分为连续片段，并写出 `trajectory.npz`、`metadata.json`、图像和 `cleaning_report.json`。

**原始数据不能直接用于训练。** 即使录制校验通过，也可能没有符合条件的状态转移，例如发送端未提供有效的标准手部关节反馈。默认情况下，清洗程序拒绝写出空结果。使用 `--allow-empty` 可生成空片段及诊断报告。请检查报告中的 `training_blockers`。当前尚未实现 pi05 适配器，不会生成 `datasets/pi05_ahfe/` 下的模型输入文件。

## 17 维关节顺序

机械臂切片 [0:6]，灵巧手切片 [6:17]。索引从 0 开始，切片不含右端点。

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

## 开发与测试

~~~shell
python -m pip install -e ".[web,dev]"
python -m pytest -q
~~~

如需验证浏览器操作，请安装 Microsoft Edge 和 Python 包 `playwright`，再运行 `python tests/browser_smoke.py`。

本项目提取自 [AVP-SG100 的 Biyi 分支](https://github.com/YSJHYX/AVP-SG100/tree/ea42ab6f4785b30dc5874deb4af66fea0b332f03)，沿用 [MIT 许可证](LICENSE)。

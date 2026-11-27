# SERES Go2 四足机器狗测试控制台

面向 Unitree Go2 的 Windows 桌面上位机，用于测试工况编排、三维状态预览、实时遥测和运行日志追溯。启动后默认连接模拟设备，可以直接体验手动控制和自动化测试流程。

## 功能

| 模块 | 功能 |
| --- | --- |
| 设备总览 | 显示 Go2 URDF 模型、最近 30 秒速度趋势和关键读数。支持鼠标旋转、缩放及点击模型上的电机查看反馈。 |
| 实时遥测 | 查看位置、姿态、IMU、足端力原始值、电池电量、总线电压与电流，以及 12 路关节的温度、估算扭矩、角度和角速度。可用字段取决于数据来源。 |
| 机器狗控制 | 模拟模式支持站立、行走、待机和多种步态。新版 Go2 SDK2 桥接提供姿态、方向、步态、阻尼、交互动作及设备设置。 |
| 测试管理 | 保存和复用多步骤用例，配置速度、持续时间和循环次数。步骤在收到匹配反馈后开始计时。 |
| 设备连接 | 配置 Go2 SDK2 桥接、UT3200 串口采集和项目 UDP 监听。 |
| 运行日志 | 持久化记录连接变化、操作、指令返回码、状态确认和异常，支持筛选与 CSV 导出。 |

## 快速开始

在仓库根目录打开 PowerShell。使用 Python 3.10 或以上版本。已有 QtPy、NumPy 与 PySide6 或 PyQt5 的环境可直接启动。

```powershell
python -m pip install -r .\SeresGo2-Control\requirements.txt
$env:QT_API = 'pyside6'
python .\SeresGo2-Control\start.py
```

如果使用已有的 PyQt5 环境，将 `QT_API` 改为 `pyqt5`，然后执行启动命令。打开「机器狗控制」可试运行模拟工况，在「实时遥测」和「运行日志」查看反馈。测试用例和日志存放在当前用户的应用数据目录。

## Windows EXE 打包

在含有 PyQt5、QtPy、NumPy、Pillow 和 PyInstaller 的 Windows Python 环境中，于仓库根目录执行以下命令。

```powershell
python -m PyInstaller --noconfirm .\SeresGo2-Control\SeresGo2-Control.spec
```

生成的程序位于 `dist/SeresGo2-Control.exe`。单文件包含 Go2 模型、界面资源和项目采集脚本。真机连接使用下文的 Linux 桥接。

## 目录与依赖

```text
.
├── README.md
├── go2_description.urdf       # Go2 连杆与关节定义
├── SeresGo2-Control/           # Windows 控制台
│   ├── start.py
│   ├── assets/                # 模型网格与界面资源
│   ├── bridge/                # Linux SDK2 桥接源码
│   └── tests/
├── Seres-RoboDog-main/         # UT3200、UDP 采集脚本及通道配置
└── unitree_sdk2-main/          # Linux 桥接使用的外部 SDK
```

- **模拟模式**需要 `SeresGo2-Control/`、根目录的 `go2_description.urdf` 及 Python 运行依赖。请保留两者的相对位置。
- **UT3200 和 UDP**依赖同级的 `Seres-RoboDog-main/`。UT3200 通过 QtSerialPort 或 `pyserial` 读取配置启用的通道。UDP 显示发送地址和原始字段，绕组温度、壳温与单电机电流的映射有待确认报文定义。
- **Go2 真机**需要一台与 Go2 同网的 Linux 网关。将官方 SDK2 源码放到 `unitree_sdk2-main/`，或在构建时用 `UNITREE_SDK2_DIR` 指定路径。Windows 端通过 SSH 启动桥接程序，读取 `rt/sportmodestate` 和 `rt/lowstate`。 [Unitree SDK2 上游仓库](https://github.com/unitreerobotics/unitree_sdk2)

## 真机接入与验证状态

请按部署说明编译 Linux 桥接，在「设备连接」填写 SSH 地址、桥接程序路径和网卡名。初次连接使用只读模式，先检查两路 DDS 和关节、电池读数，再进行站立、停止和短时低速直行验收。真机直行上限设为 0.50 m/s。详见[部署与操作说明](SeresGo2-Control/README.md#go2-真机接入)。

已在 Windows / PyQt5 环境通过 35 项自动化测试，覆盖模拟控制、界面、SDK2 桥接协议和日志等流程，并完成 UDP 本机回环验证。Linux 桥接编译、Go2 真机通信和 UT3200 实机采集仍待现场验收。SDK2 的 `tau_est` 是估算扭矩，电机温度测点类型取决于设备定义。

开发人员可运行 `python ./SeresGo2-Control/interface_example.py simulate` 验证模拟用例。`interface_example.py` 还提供 `read-sdk` 子命令和 `read_sdk_snapshot()` 函数，用于通过只读桥接读取运动、关节及电池快照。

包含 `Seres-RoboDog-main/` 的完整工作区可从根目录运行以下测试。

```powershell
Set-Location .\SeresGo2-Control
python -B -m unittest discover -s tests -v
```

## 第三方资源

Unitree 网格和 SDK 保留各自的许可声明。公开分发前，请分别确认控制台源码、Seres-RoboDog 接口代码和赛力斯标识的发布授权。 [网格许可](SeresGo2-Control/assets/go2/LICENSE) · [SDK 上游许可](https://github.com/unitreerobotics/unitree_sdk2/blob/main/LICENSE)

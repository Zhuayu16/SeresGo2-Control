<h1 align="center">SERES Go2 四足机器狗测试控制台</h1>

<p align="center">Unitree Go2 的 Windows 上位机，集成三维预览、运动控制、工况编排、热管理监控和运行日志。</p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#界面与操作">界面与操作</a> ·
  <a href="#真机接入">真机接入</a> ·
  <a href="#开发与打包">开发与打包</a>
</p>

![SERES Go2 设备总览，显示可旋转的 URDF 模型、关节温度和扭矩、速度趋势及工况执行记录](docs/images/console-overview.png)

<p align="center"><sub>设备总览 · 本地模拟行走实录，截图读数来自模拟器。</sub></p>

## 快速开始

首次使用可在 Windows PowerShell 中克隆项目并运行。运行环境为 Python 3.10 或以上版本，默认使用本地模拟设备。

```powershell
git clone https://github.com/Zhuayu16/SeresGo2-Control.git
Set-Location .\SeresGo2-Control
python -m pip install -r .\SeresGo2-Control\requirements.txt
$env:QT_API = 'pyside6'
python .\SeresGo2-Control\start.py
```

热管理监控使用 PySide6 环境。已有 Conda 环境包含 PyQt5、QtPy 和 NumPy 时，可将 `QT_API` 设为 `pyqt5` 使用运动控制和遥测功能。

启动后展开「机器狗控制」，进入「测试管理」。选择「直立 → 行走 → 待机」，点击「载入预设」和「运行完整用例」。右侧显示当前步次、进度以及指令与反馈记录。也可进入「运动控制」单独选择工况，点击「发送指令」。

## 界面与操作

| 页面 | 主要用途 |
| --- | --- |
| **设备总览** | 旋转、滚转或缩放 Go2 URDF 模型，查看最近 30 秒的速度趋势。点击关节可读取电机温度、扭矩及可用的电流信息。 |
| **实时遥测** | 查看机器人运动状态、位置、姿态、IMU、足端力原始值、电池数据和 12 路关节反馈。 |
| **机器狗控制 / 运动控制** | 选择方向、步态、姿态或阻尼工况。真机根据桥接能力提供交互动作和设备设置。 |
| **机器狗控制 / 测试管理** | 编排多步骤用例，设置运动模式、步态、速度、持续时间和循环次数。支持保存、试跑单步和运行完整用例。 |
| **机器狗控制 / 设备连接** | 设置 Go2 SDK2 网关、UT3200 温度仪或项目 UDP 监听。 |
| **机器狗控制 / 运行日志** | 按来源和类别查看连接、指令、反馈和异常，支持筛选与导出 CSV。右侧执行记录按本次会话展示。 |
| **热管理监控** | 独立启停机器狗 UDP、UT3200 和 PRE203 热像仪采集，查看曲线和视频，保存 CSV。 |

工具栏可切换中文／English 与深浅主题。软件急停会锁定本次会话的运动操作，并请求设备停止。

在热管理监控中，UT3200 和热像仪可在等待连接时取消。单台设备连接失败后，其他采集和存储操作仍可继续。 [热管理设备配置](SeresGo2-Control/README.md#热管理设备)

<details>
<summary>查看测试管理界面</summary>

![低中高速阶梯预设的工况步骤、实时进度与执行记录](docs/images/test-management.png)

上图为模拟器运行「低中高速阶梯」预设。可确认的步骤收到匹配状态后开始计时，并在结束时等待停止反馈。

</details>

## 真机接入

```text
Windows 控制台 ── SSH ── Linux 桥接 ── Unitree SDK2 DDS ── Go2
      ├── Windows 串口 ── UT3200 温度仪
      └── UDP 监听 ◀──── 项目设备报文
```

1. 在与 Go2 同网的 Linux 网关上，使用官方 Unitree SDK2 构建 `seres_go2_bridge`。 [桥接构建步骤](SeresGo2-Control/README.md#go2-真机接入) · [Unitree SDK2](https://github.com/unitreerobotics/unitree_sdk2)
2. 在「设备连接」填写 SSH 地址、桥接程序绝对路径和 Go2 数据网卡。先使用只读连接，确认运动和低层 DDS 均在线。
3. 现场准备好后，再申请本次会话运动授权。首次联调按站立、停止、短时低速直行的顺序核对指令与实体反馈。

| 数据来源 | 当前读取范围 |
| --- | --- |
| `rt/sportmodestate` | 运动模式、步态、错误码、位置、速度、姿态、IMU 和足端力原始值 |
| `rt/lowstate` | 电量、母线电压和电流、12 路关节角度、角速度、电机温度、估算扭矩 `tau_est` |
| UT3200 | 通过 Windows 串口读取配置启用的测温通道，默认 CH1–CH4 |
| 项目 UDP | 接收源地址和原始逗号分隔字段，业务字段映射等待设备方确认 |

SDK 应答和动作确认在界面及日志中分别记录。具备对应反馈的工况由 DDS 状态确认，仅有应答的动作交由现场核对。Linux 桥接部署、真机动作及 UT3200 实机采集需按目标设备验收。

## 开发与打包

| 源码入口 | 职责 |
| --- | --- |
| [start.py](SeresGo2-Control/start.py) | 启动窗口、连接各页面、管理设备会话 |
| [motion_control.py](SeresGo2-Control/motion_control.py) | 定义工况、测试用例、反馈状态和执行器 |
| [sdk_transport.py](SeresGo2-Control/sdk_transport.py) · [bridge](SeresGo2-Control/bridge) | Windows 至 Linux 的通讯与 Go2 SDK2 调用 |
| [project_inputs.py](SeresGo2-Control/project_inputs.py) | UT3200 串口及项目 UDP 采集 |
| [interface_example.py](SeresGo2-Control/interface_example.py) | 可复用的本地模拟流程与只读遥测示例 |

**验证源码**。在仓库根目录按当前环境选择 Qt 绑定，再运行以下命令。测试覆盖工况执行、界面、桥接协议与日志。

```powershell
python .\SeresGo2-Control\interface_example.py simulate
Push-Location .\SeresGo2-Control
python -B -m unittest discover -s tests -v
Pop-Location
```

**生成 Windows EXE**。现有 PyQt5 打包配置适用于运动控制和遥测。热管理监控可通过上文的 PySide6 源码入口运行。在 Windows x64 Python 环境中执行以下命令生成 `dist\SeresGo2-Control.exe`。 [PyInstaller 构建配置](SeresGo2-Control/SeresGo2-Control.spec)

```powershell
python -m pip install PyQt5 QtPy NumPy Pillow PyInstaller
python -m PyInstaller --noconfirm .\SeresGo2-Control\SeresGo2-Control.spec
```

用例和运行日志存放在当前用户的应用数据目录。具体的视角操作、通道配置和真机连接方式见应用手册。[部署与操作手册](SeresGo2-Control/README.md)

## 第三方资源

模型网格与 SDK 沿用各自的上游许可。SERES 标识用于项目界面展示。 [Go2 模型网格许可](SeresGo2-Control/assets/go2/LICENSE) · [Unitree SDK2 许可](https://github.com/unitreerobotics/unitree_sdk2/blob/main/LICENSE)

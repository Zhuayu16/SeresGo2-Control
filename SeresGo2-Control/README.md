# 赛力斯 Go2 四足机器狗能量管理平台

Windows 上位机，默认使用模拟设备。控制台包括设备总览、实时遥测、手动控制、自动化测试、设备连接和运行日志。工具栏可以切换深浅主题。

## 启动

在本目录运行以下命令。已有 PyQt5、QtPy 和 NumPy 的环境可以直接运行 `python start.py`。

```powershell
python -m pip install -r requirements.txt
$env:QT_API = "pyside6"
python start.py
```

如果 Conda 环境已包含 QtPy、PyQt5 和 NumPy，可在本目录复用该环境：

```powershell
$env:QT_API = 'pyqt5'
python .\start.py
```

## 操作

- **设备总览**显示 Go2 URDF 模型和最近 30 秒的速度趋势，可切换透视和侧视。机器狗控制页显示同一设备会话的侧视图。
- **界面缩放**随窗口尺寸整体调整，文字、控件和面板按同一比例缩放。拖动分隔条可单独调整面板大小，双击可恢复默认布局。
- **机器狗控制**可以发送直立、行走和待机指令，收到匹配状态后确认。自定义测试支持慢走、快走、转弯和原地踏步，以及目标速度和持续时间。自定义工况到时请求停止，普通行走可通过工具栏的「停止运行」结束。
- **测试管理**提供典型预设及自定义多步骤用例。可修改步骤模式、步态、速度、持续时间、顺序和循环次数，并保存、重新打开。步骤收到匹配反馈后开始计时，用例结束后等待停止确认。
- **模拟连接**可从工具栏断开和恢复。手动行走和自动化用例都会持续检查设备反馈。若断线或停止超时导致停止状态未确认，恢复通信后点击「重试停止」。收到匹配的停止反馈后可发送新工况。
- **运行日志**按时间、来源和类别记录连接变化、操作、命令返回码、确认和异常。可按类别和文本筛选并导出 CSV。数据库 `events.sqlite3` 位于当前用户的应用数据目录，保留约 50,000 条最近记录。
- **退出软件**时，正在运行的工况会先请求停止。收到确认后窗口自动关闭。若停止未确认，重新关闭窗口时会提示操作员在设备端确认。

用例保存在当前用户的应用数据目录。新目录尚未保存用例时，会读取同一系统账户下原演示版的数据文件。每个应用数据目录同时只允许启动一个控制台，以避免多个窗口覆盖彼此的用例修改。

## Go2 模型与运动

程序从上一级目录读取 `go2_description.urdf`，使用其中的连杆原点、关节轴和限位。启动后，在「机器狗控制」发送指令可查看直立、行走和待机，也可选自定义步态。测试管理中的跳跃预设会改变模型高度。模型在反馈中断时保留最后接收的姿态。

两处模型视图均可用左键拖动环绕、右键拖动滚转、滚轮缩放、左键双击复位。左下角的 XYZ 指示器随视角更新，「透视」和「侧视」可恢复相应预设。

`assets/go2/detail.npz` 保留 Unitree 7 个 DAE 网格的原始三角面、法线和材质，使用 Qt 自带的 OpenGL 深度缓冲绘制。没有可用 OpenGL 上下文时使用 `assets/go2/meshes.npz` 显示「兼容预览」。两种模式均使用本地资源，许可见 `assets/go2/LICENSE`。[Unitree Go2 网格源文件](https://github.com/unitreerobotics/unitree_ros/tree/157ff950351e5f535e03c5d85a16b7d594b3dbcc/robots/go2_description/dae)

生成原始网格使用 `pycollada` 和 `python tools/prepare_go2_meshes.py <DAE目录> assets/go2/detail.npz --full-detail`。转出兼容网格另需 `vtk`，运行 `python tools/prepare_go2_meshes.py <DAE目录> assets/go2/meshes.npz`。

模拟模式下，步态由足端轨迹和连杆运动学计算。真机模式下，模型使用 SDK2 的关节角与 IMU 姿态。两处预览都可点击电机标记，或用下拉框选择关节。模拟读数明确标为模拟，SDK2 `tau_est` 为估算扭矩，电机温度字段未标注传感器位置。电机电流在缺少设备信号时显示「—」。

## 回归验证

在项目目录运行以下命令。测试使用当前 `QT_API` 指定的 Qt 绑定、模拟设备和临时用例目录。

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
python -B -m unittest discover -s tests -v
```

## Go2 真机接入

Windows 控制台通过 SSH 启动 Linux 桥接程序。桥接使用同目录的 `unitree_sdk2-main` 和 Go2 官方 SDK2 DDS。SDK 的预编译库面向 Linux x86_64、aarch64。请在带 Linux 有线网口的网关上构建，或在支持 SSH 和 SDK2 的 Go2 开发平台上构建。DDS 网卡需接入目标 Go2 所在网络。同一 DDS 网络上应只有一台用于实验的 Go2。

1. 把 `SeresGo2-Control/bridge` 和 `unitree_sdk2-main` 复制到 Linux 网关。下面以在两者父目录执行为例，构建目录保留供运行时加载随 SDK 附带的 DDS 库。

   ```bash
   cmake -S SeresGo2-Control/bridge -B build-go2 -DUNITREE_SDK2_DIR="$PWD/unitree_sdk2-main"
   cmake --build build-go2 --parallel
   realpath build-go2/seres_go2_bridge
   ip -br addr
   ```

2. Windows 用 `ssh operator@网关地址` 验证主机指纹，并准备 SSH 密钥登录。控制台使用非交互 SSH 和已验证的主机密钥。桥接只通过该 SSH 会话收发数据，无需另外开放应用端口。
3. 在「设备连接」填写 Linux 网关 SSH 地址、构建产物绝对路径和 Linux 的 Go2 网卡名。保持运动许可未勾选，点击「连接 / 重连」。等待运动 DDS 和低层 DDS 都在线，在「实时遥测」核对设备姿态、温度和电池电量。若只有一条 DDS 在线，可以继续检查该路反馈。连接失败时查看「运行日志」中的 SDK/SSH 诊断。
4. 需要运动时，在有现场人员和遥控器的试验区域勾选「本次连接允许申请运动控制」并重连。设备静止且双路反馈均正常时，可点击「授权本次会话运动控制」。首次现场验收先验证站立与停止，再做短时、低速直行。程序支持 `StandUp`、`Move(vx,0,0)` 和 `StopMove`。从直行切换到站立时，先请求停止步态，之后按实际站立反馈确认。直行上限为 0.50 m/s。真机用例会在执行前检查全部步骤，模拟专用待机、跳跃、快走、转弯和原地踏步不属于本版真机工况。

SDK 返回 0 后，上位机仍会等连续三帧匹配的实际状态才确认。在直行期间，桥接收到 Windows 心跳并且 DDS 更新正常才会持续发送速度。若心跳或反馈丢失，桥接请求 `StopMove`，上位机依据设备后续反馈显示停止确认。停止未确认时请现场确认设备状态，使用相同的控制设置重连并重试停止。软件的「停止运行」为 SDK 正常停止命令。站立验收使用静止状态与机体高度，实际固件模式和判定阈值需在目标机器人上验收。

| 数据源 | 已接入信息 |
| --- | --- |
| `rt/sportmodestate` | 运动与步态代码、运动错误码、位置、机体高度、速度、偏航速率、IMU、足端力原始值 |
| `rt/lowstate` | 电量、总线电压与电流、12 路电机角度/角速度、温度、估算扭矩、SDK `lost` 字段 |
| UT3200 | 启用通道由 `Seres-RoboDog-main/signals_config.json` 配置，当前为 CH1–CH4 |
| 项目 UDP | 源地址和逗号分隔的原始字段。待设备端确认报文字段顺序及单位后，才能映射到绕组温度、壳温、电机电流等信号 |

UT3200 单独接入 Windows 串口。可使用现有 Conda 中的 QtSerialPort，或使用项目 HAL 的 `pyserial`。填写实际 COM 端口。若仪器已启动采样，可直接读取；根据实验设置也可勾选按项目配置启动 K 型热电偶采样。断线、开路或无效值显示「—」，保持原通道对应关系。项目 UDP 默认监听 8080，可改为实验室指定的地址和端口。

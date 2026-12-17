<h1 align="center">SERES Go2 四足机器狗测试控制台</h1>

<p align="center">面向四足机器狗运动测试与热管理的 Windows 上位机</p>
<p align="center">
  <a href="https://github.com/Zhuayu16/SeresGo2-Control/releases/latest">下载 Windows EXE</a> ·
  <a href="#快速上手">快速上手</a> ·
  <a href="#设备接入">设备接入</a> ·
  <a href="#源码运行与构建">源码与构建</a>
</p>

![设备总览中的 Go2 三维模型、关节数据与运行趋势](docs/images/console-overview.png)

<p align="center"><sub>设备总览 · 模拟设备画面</sub></p>

## 快速上手

在 [GitHub Releases](https://github.com/Zhuayu16/SeresGo2-Control/releases/latest) 下载 `SeresGo2-Control.exe`，在 Windows x64 上双击运行。单文件版包含 Python 运行时和热管理页面所需依赖。

1. 软件默认进入模拟连接。打开「设备总览」，拖动三维视图旋转模型，点击关节查看温度和扭矩。
2. 展开「机器狗控制」→「测试管理」，载入「直立 → 行走 → 待机」预设，点击「运行完整用例」。
3. 在右侧查看步骤、执行反馈和停止确认。「运行日志」支持筛选与 CSV 导出。

<details>
<summary>查看测试管理界面</summary>

![测试管理中的工况步骤与执行记录](docs/images/test-management.png)

</details>

## 工作区

| 页面 | 用途 |
| --- | --- |
| 设备总览 · 实时遥测 | 三维姿态、运动状态、电池、IMU、关节温度与估算扭矩 |
| 机器狗控制 | 单步动作、测试用例、连接配置和运行日志 |
| 热管理监控 | 机器狗 UDP、UT3200 串口测温、PRE203 热成像、趋势曲线与 CSV |

用例、日志数据库和热管理 CSV 保存在当前用户的应用数据目录。使用「运行日志」可追溯指令、反馈和连接异常。

## 设备接入

| 通道 | 配置与用途 |
| --- | --- |
| 赛力斯 SD1 | 在「设备连接」填写机器狗地址。本机 UDP `8090` 接收周期状态，机器狗 UDP `8091` 接收直立、直行和停止指令。 |
| Go2 网关 | 通过 SSH 连接 Linux 网关，由桥接程序访问 Unitree SDK2。填写网关地址、桥接路径和设备网卡。 |
| 热管理 UDP | 本机 UDP `8080` 接收左前髋绕组温度、壳温和电流，字段配置见 [signals_config.json](SeresGo2-Control/saidog/signals_config.json)。 |
| UT3200 与 PRE203 | 温度仪通过串口连接。热像仪在「热管理监控」→「IRCam 设置」填写 RTSP 地址。连接等待可取消，采集和 CSV 可分别启停。 |

真机连接后先核对遥测和静止状态，再授权当前会话的运动控制。网关构建、状态确认和温度采集配置见[项目技术说明](SeresGo2-Control/README.md)。热管理界面参考 [SaiDog](https://github.com/ZAGERTECH/SaiDog)。

## 源码运行与构建

在 Windows PowerShell 中从仓库根目录执行以下命令。当前发布构建使用 Python 3.12 x64。

```powershell
python -m pip install -r .\SeresGo2-Control\requirements.txt
$env:QT_API = 'pyside6'
python .\SeresGo2-Control\start.py
```

运行回归测试和构建单文件 EXE。

```powershell
Push-Location .\SeresGo2-Control
python -B -m unittest discover -s tests -v
Pop-Location
python -m pip install PyInstaller Pillow
python -m PyInstaller --noconfirm .\SeresGo2-Control\SeresGo2-Control.spec
```

构建产物位于 `dist\SeresGo2-Control.exe`。网格沿用[上游许可](SeresGo2-Control/assets/go2/LICENSE)。

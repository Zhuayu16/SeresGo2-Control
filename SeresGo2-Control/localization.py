"""Chinese and English display labels. Protocol values and saved names stay unchanged."""

import re

from qtpy import QtCore as C
from qtpy import QtWidgets as W

from motion_control import GAITS, GO2_ACTIONS, MODES, MOTOR_NAMES, PRESETS

LABELS = dict(line.split("|", 1) for line in """
赛力斯 · 四足机器狗能量管理平台|SERES Quadruped Test Platform
四足机器狗测试控制台|Robot Test Console
赛力斯  /  测试与采集|SERES / Test and Acquisition
设备总览|Overview
实时遥测|Telemetry
机器狗控制|Robot Control
运动控制|Motion Control
热管理监控|Thermal Monitoring
重新加载|Reload
测试管理|Tests
设备连接|Connections
运行日志|Logs
工作区|Workspace
设备|Device
设备反馈|Robot Feedback
反馈正常|Feedback OK
反馈在线|Online
等待反馈|Waiting for data
离线|Offline
已离线|Offline
等待设备反馈|Waiting for feedback
运行状态|Run Status
执行记录|Session Events
等待指令|Awaiting command
尚未运行|No run
尚未运行用例|No test running
实时速度  m/s|Speed  m/s
纵向速度  m/s|Forward speed  m/s
姿态 R/P/Y · °|Attitude R/P/Y · °
动作|Action
阶段|Phase
速度 vx / vy / vyaw|Velocity vx / vy / vyaw
故障|Fault
位置 X/Y/Z · m|Position X/Y/Z · m
运动模式|Mode
运动状态|Motion
切换浅色|Light
切换深色|Dark
断开连接|Disconnect
连接|Connect
停止运行|Stop
重试停止|Retry Stop
软件急停|Software E-stop
急停已锁定|E-stop Active
解除急停|Reset E-stop
锁定上位机运动操作，并通过当前控制链路请求停止。|Lock motion controls and request a stop over the active connection.
就绪|Ready
等待工况反馈|Waiting for motion feedback
用例执行中|Test running
等待停止反馈|Waiting for stop confirmation
工况已确认|Motion confirmed
用例已完成|Test complete
已停止|Stopped
执行异常|Run failed
停止未确认|Stop unconfirmed
停止状态未确认|Stop unconfirmed
手动运行中|Manual run
急停锁定|E-stop active
模拟设备|Simulator
自研机器狗|SERES robot
赛力斯机器狗|SERES robot
等待周期帧|Waiting for status
模拟数据|Simulated
真机|Robot
查看连接状态、姿态和关键读数。|View connectivity, pose, and readings.
数据源|Source
地面速度|Ground Speed
纵向速度|Forward Speed
侧向速度|Lateral Speed
最高电机温度|Peak Motor Temp.
电池电量|Battery Charge
机器狗姿态|Robot Pose
透视|Perspective
侧视|Side
位置单位 m  ·  姿态单位 °|Position in m · angles in °
姿态单位 °  ·  速度单位 m/s|Attitude in ° · speed in m/s
速度趋势|Speed Trend
m/s  ·  最近 30 s|m/s · last 30 s
纵向速度 m/s  ·  最近 30 s|Forward speed m/s · last 30 s
进入机器狗控制|Robot Control
打开测试管理|Open Tests
设备反馈中断|Feedback lost
选择目标工况，发送指令后在右侧查看设备确认。|Select a motion, then check the robot feedback after sending.
发送指令|Send
目标工况|Target Motion
常用|Common
方向与步态|Gaits
姿态与动作|Poses
模式与地形|Modes
交互动作|Actions
高级动作|Advanced
设备设置|Settings
横滚|Roll
俯仰|Pitch
偏航|Yaw
低速档|Low
标准档|Normal
高速档|High
开启|On
关闭|Off
SDK 已应答|SDK Accepted
等待现场确认|Awaiting on-site confirmation
设备设置和查询的返回结果显示在执行记录中。|See the execution log for settings and query results.
平移速度用 m/s，原地转向角速度用 rad/s。|Use m/s for translation and rad/s for pivots.
此动作需连接并授权真机后执行。|Connect and authorize the robot before running this action.
单独下发，返回 SDK 应答。动作结束请核对设备状态并点击「停止运行」。|Send as a single action. After verifying the robot on site, press Stop.
当前桥接不支持此动作，请更新 Linux 桥接程序。|Update the Linux bridge to enable this action.
慢走直行|Walk Forward
自定义测试|Custom Test
指定步态、速度和持续时间|Set gait, speed, and duration
保持站立 · 静态功耗与姿态保持|Hold standing posture
静止待命 · 功耗与温升基线|Standby for power and thermal baseline
模拟 · 限时|Timed simulation
姿态响应|Pose Preview
限时|Timed
步态|Gait
速度|Speed
持续时间|Duration
收到状态反馈后确认切换。使用上方「停止运行」结束行走。|Wait for feedback to confirm the motion. Use Stop to end walking.
限时运行，时间结束后等待设备确认停止。|The app waits for stop confirmation after the timer ends.
设备静止且反馈正常后，可以开始限时测试。|Start when the robot is stationary and feedback is healthy.
没有运动状态反馈，不能把工况标成已运行。|Motion cannot be marked running without status feedback.
保持所选姿态。到时等待停止反馈。|Hold the selected pose until the timer ends.
无平移|In place
目标速度|Target speed
到时等待停止反馈。|Wait for stop confirmation when time expires.
停止状态未确认。设备在线后可点击「重试停止」。|Stop unconfirmed. Retry when the robot comes online.
软件急停锁定中。确认停止后，在顶部解除急停。|E-stop is active. Reset it after confirming the robot has stopped.
在「设备连接」中确认双路 DDS 反馈并授权运动控制。|Check both DDS streams and authorize control in Connections.
该工况可在模拟模式运行。当前网关支持站立和低速直行。|Available in simulation. The current gateway supports standing, slow forward motion, and damping on updated gateways.
阻尼会解除主动站立支撑，请先确认设备静止并留足空间。|Damping releases active standing support. Check that the robot is stationary and clear of obstacles.
当前桥接不支持阻尼，请更新 Linux 桥接程序。|Update the Linux bridge to enable damping.
请先确认设备静止，再发送阻尼指令。|Confirm the robot is stationary before sending damping.
待赛力斯确认爬楼指令、适用楼梯及完成反馈。|Stair command, compatible stairs, and completion feedback await confirmation.
选择用例、编排步骤，再按当前设备能力执行。|Choose a test, edit its steps, and run it when compatible.
步骤只使用 SD1 已确认的动作：直立保持、待机和八种行走。|Steps use only confirmed SD1 actions: hold stand, idle, and eight walk actions.
1  选择用例|1  Choose Test
2  编排步骤|2  Edit Steps
3  保存与运行|3  Save and Run
载入预设|Load Preset
新建|New
已保存用例|Saved Tests
打开|Open
删除|Delete
用例名称|Test Name
输入用例名称|Enter a test name
循环次数|Repeat
 次| runs
步骤|Step
速度 (m/s)|Speed (m/s)
持续 (s)|Duration (s)
添加步骤|Add Step
复制步骤|Duplicate Step
↑ 上移|↑ Up
↓ 下移|↓ Down
删除步骤|Delete Step
保存用例|Save Test
保存修改|Save Changes
另存为|Save As
试跑选中步|Run Selected
运行完整用例|Run Full Test
执行中|Running
可运行当前用例|Ready to run
等待设备静止且反馈正常|Waiting for a stationary robot and healthy feedback
请输入用例名称|Enter a test name
急停锁定中。确认停止后，在顶部解除急停。|E-stop is active. Reset it after confirming the robot has stopped.
待联调|Integration pending
查看运动状态、供电、惯性测量和各关节反馈。|View motion, power, IMU, and joint telemetry.
查看 SD1 动作、速度、姿态、电源和关节帧。|View the SD1 action, speed, attitude, power, and joint frames.
关节电机|Joint Motors
机体高度|Body Height
横滚 / 俯仰 / 偏航（°）|Roll / Pitch / Yaw (°)
总线电压 / 电流|Bus Voltage / Current
运动模式 / 步态代码|Mode / Gait Code
机体速度 XYZ（m/s）|Body Velocity XYZ (m/s)
陀螺仪 XYZ（rad/s）|Gyro XYZ (rad/s)
加速度 XYZ（m/s²）|Acceleration XYZ (m/s²)
位置 XYZ（m）|Position XYZ (m)
足端力原始值|Raw Foot Forces
偏航角速度|Yaw Rate
关节|Joint
温度 °C|Temp. °C
扭矩 N·m|Torque N·m
电流 A|Current A
角度 rad|Angle rad
角速度 rad/s|Rate rad/s
lost 原始值|Raw Lost Count
电机温度测点类型未标注。扭矩为估算值。|The temperature sensor location is not specified. Torque is estimated.
配置机器狗网关、温度仪和 UDP。|Configure the robot gateway, temperature meter, and UDP link.
当前使用模拟设备|Simulator connected
Linux 网关 SSH|Linux Gateway SSH
桥接程序路径|Bridge Path
数据网卡|Network Interface
本次连接允许申请运动控制|Allow authorization for this connection
连接 / 重连|Connect / Reconnect
返回模拟|Use Simulator
诊断日志|Diagnostics
授权本次会话运动控制|Authorize Motion
解除运动授权|Revoke Authorization
授权翻滚、倒立与前扑|Authorize Flips and Handstand
解除翻滚授权|Revoke Flip Authorization
默认只读。授权后支持站立、低速直行和停止，新版桥接支持阻尼。|Read-only by default. Authorized control supports standing, slow forward motion and stop. Damping requires the updated bridge.
默认只读。行走和常规动作使用本次会话授权。翻滚、倒立和前扑需要另一次授权。|Read-only by default. Walking and ordinary actions use the session authorization. Flips, handstands and pounces need a separate authorization.
翻滚、倒立和前扑需在「设备连接」单独授权。|Authorize flips, handstands and pounces separately on the Connections page.
翻滚、倒立或前扑将单独执行。动作结束请核对设备状态并点击「停止运行」。|Flips, handstands and pounces are sent separately. After checking the robot, press Stop.
请先授权本次会话的行走控制。|Authorize walking for this session first.
请先完成停止确认。|Confirm the stop first.
确认周围空间足够完成翻滚、倒立或前扑，且现场可以急停。是否单独授权？|Confirm there is room for a flip, handstand or pounce, and that someone on site can stop the robot. Authorize this separately?
控制已授权 · 翻滚已授权|Motion and flips authorized
正在确认桥接停止…|Confirming bridge stop…
UT3200 · 串口温度采集|UT3200 Serial Temperature
串口|Serial Port
例如 COM4|e.g. COM4
连接仪器|Connect Meter
断开仪器|Disconnect Meter
按项目配置启动 K 型热电偶采样|Start type K thermocouple sampling
未连接 · 通道按项目配置显示|Disconnected · showing configured channels
启用通道|Enabled Channel
赛力斯自研机器狗 · UDP|SERES Robot UDP
机器狗地址|Robot Address
例如 192.168.1.50|e.g. 192.168.1.50
指令端口|Command Port
监听端口|Listen Port
连接自研机器狗|Connect SERES Dog
重新连接|Reconnect
行走、站立和停止走 SD1。状态收在本机 8090，指令发往机器狗 8091。热管理仍用 8080。|Stand, walk and stop use SD1. Status arrives on local port 8090 and commands go to the robot on 8091. Thermal monitoring still uses 8080.
未连接 · 授权后才能下发动作|Disconnected · authorize before sending motion
自研机器狗 UDP 已断开 · 请查看运行日志|SERES UDP closed · see Logs
链路中断 · 已发送停止|Link lost · stop sent
SD1 在线|SD1 online
正在等待 SD1 周期帧|Waiting for an SD1 status frame
已断开 · 请查看运行日志|Closed · see Logs
关节数据来自 SD1 的 J 帧。未收到的测点保持空白。|Joint values come from SD1 J frames. Missing joints stay blank.
关节温度、扭矩、电流、角度和角速度按 SD1 关节帧显示。未收到的测点保持空白。|Joint temperature, torque, current, angle, and rate come from SD1 joint frames. Missing samples stay blank.
等待 SD1 周期帧|Waiting for an SD1 status frame
电量 / 电压 / 电流|Charge / Voltage / Current
已完成|Completed
失败|Failed
直立保持|Hold stand
常速直行|Cruise
慢速直行|Slow walk
快速直行|Fast walk
行进左转|Turn left
行进右转|Turn right
原地左转|Pivot left
原地右转|Pivot right
上楼梯|Stairs up
下楼梯|Stairs down
最近 30 秒的纵向速度|Forward speed, last 30 s
正在确认机器狗停止…|Confirming robot stop…
桥接已断开 · 请查看运行日志|Bridge disconnected · see Logs
正在建立网关连接|Connecting to the gateway
监测中|Monitor only
控制已授权|Motion authorized
等待|Waiting
在线|Online
正在接收|Receiving
等待有效数据|Waiting for valid data
已关闭|Closed
记录连接、操作、指令返回、工况反馈和异常。|Review connections, operations, command results, and errors.
全部类别|All Categories
系统|System
通信|Connection
用例|Test
指令|Command
执行|Execution
反馈|Feedback
异常|Error
桥接|Bridge
搜索设备、指令、错误码|Search devices, commands or error codes
导出 CSV|Export CSV
最近 500 条匹配记录 · 导出包含全部匹配结果|Most recent 500 matches · export includes all matches
本地时间|Local Time
类别|Category
事件详情|Event Details
已断开连接|Disconnected
真机 · SDK2|Robot gateway
运动 DDS|Motion DDS
低层 DDS|Low-level DDS
等待有效运动反馈|Waiting for valid motion feedback
目标速度|Target speed
暂无电机数据|No motor data
电机数据已过期|Motor data expired
设备离线|Robot offline
电机温度|Temperature
电机扭矩|Torque
电机电流|Current
已确认设备停止|Robot stop confirmed
操作员触发软件急停|Operator triggered software E-stop
操作员请求停止|Operator requested a stop
软件急停已解除|Software E-stop reset
软件急停已锁定|Software E-stop latched
确认设备已停稳、现场条件允许后解除急停。是否解除？|Reset E-stop after verifying the robot is stopped and the area is clear?
解除软件急停|Reset Software E-stop
指令未发送|Command Not Sent
无法试跑步骤|Cannot Run Step
无法运行用例|Cannot Run Test
用例有未保存的修改|Unsaved Test Changes
放弃当前用例的修改？|Discard the current test changes?
保存失败|Save Failed
删除失败|Delete Failed
删除用例|Delete Test
新用例名称|New Test Name
连接温度仪|Connect Temperature Meter
填写仪器所在的串口。|Enter the instrument's serial port.
填写 1 到 65535 之间的端口。|Enter a port from 1 to 65535.
请先停止当前设备。|Stop the current device first.
请先停止当前运行。|Stop the current run first.
当前桥接支持直立、低速直行和阻尼（需新版桥接）。|The bridge supports standing, slow forward motion, and damping with the updated bridge.
模型加载失败 · 悬停查看原因|Model unavailable · hover for details
机器狗模型|Robot model
原始网格|Original mesh
兼容预览|Compatibility view
点击关节查看电机 · 拖动旋转|Select a joint · drag to rotate
无实时反馈|No live feedback
左前腿|Front left
右前腿|Front right
左后腿|Rear left
右后腿|Rear right
髋关节|Hip
大腿关节|Thigh
膝关节|Knee
""".strip("\n").splitlines())

MODE_EN = ("Stand", "Walk", "Standby", "Jump Demo", "Crouch", "Sit", "Balance Stand", "Recovery Stand", "Damping")
LABELS.update(zip(tuple(MODES.values())[:len(MODE_EN)], MODE_EN))
LABELS.update({name: api for name, api in GO2_ACTIONS.values()})
LABELS["爬楼"] = "Stair Climb"
for joint, name in MOTOR_NAMES.items():
    leg, axis = name.split(" · ")
    LABELS[name] = f"{LABELS[leg]} · {LABELS[axis]}"
    LABELS[f"{joint[:2]} · {name}"] = f"{joint[:2]} · {LABELS[name]}"
    LABELS[f"{joint[:2]}  {name}"] = f"{joint[:2]}  {LABELS[name]}"
LABELS.update(zip(GAITS.values(), (
    "Slow Walk", "Fast Walk", "Turn", "Step in Place", "Reverse", "Step Left", "Step Right",
    "Pivot Left", "Pivot Right", "Static Walk", "Trot", "Economic Gait",
)))
LABELS.update(zip((p.name for p in PRESETS), (
    "Standing Check", "Constant Speed Walk", "Standby Recording", "Jump Demo",
    "Fast Walk Test", "Turn Test", "Step in Place Test", "Reverse Test", "Left Step Test",
    "Right Step Test", "Left Pivot Test", "Right Pivot Test", "Static Walk Test", "Trot Test",
    "Economic Gait Test", "Crouch Test", "Sit Test", "Balance Stand Test", "Recovery Stand Test",
    "Three-Speed Sweep", "Intermittent Load", "Left / Right Turn Comparison", "Directional Motion",
    "Pose Transitions", "Thermal Observation", "Stand → Walk → Standby",
)))
# Keep records, user-defined names and protocol strings in their original form.
def display(value, language):
    if language != "en":
        return value
    if value in LABELS:
        return LABELS[value]
    if " · 待联调" in value:
        return display(value.removesuffix(" · 待联调"), language) + " · Integration pending"
    if value.startswith("目标速度 "):
        return value.replace("目标速度 ", "Target speed ", 1).replace("。到时等待停止反馈。", ". Stop confirmation follows the timer.")
    match = re.fullmatch(r"(\d+) 步 × (\d+) 轮 · 净运行 (\d+) s", value)
    if match:
        steps, rounds, seconds = match.groups()
        return f"{steps} steps × {rounds} runs · {seconds} s net"
    match = re.match(r"第 (\d+) 步：(.*)", value)
    if match:
        return f"Step {match[1]}: {display(match[2], language)}"
    if "\n" in value:
        return "\n".join(display(line, language) for line in value.splitlines())
    for prefix in ("电机温度   ", "电机扭矩   ", "电机电流   "):
        if value.startswith(prefix):
            return LABELS[prefix.strip()] + "   " + value[len(prefix):]
    if any(separator in value for separator in (" · ", "   /   ", "   ·   ")):
        parts = re.split(r"(\s+·\s+| {3}/ {3})", value)
        return "".join(display(part.strip(), language) if i % 2 == 0 else part
                       for i, part in enumerate(parts))
    return value


def translate_widgets(window, language, active_page=None):
    roots = (window,) if active_page is None else (window.toolbar, window.footer, window.sidebar, window.inspector,
                                                  active_page, window.devices)

    def apply(widget, key, getter, setter):
        current = getter()
        state = widget.property(key)
        original = state[0] if state and current == state[1] else current
        translated = display(original, language)
        if current != translated:
            setter(translated)
            widget.setProperty(key, (original, translated))

    apply(window, "languageWindowTitle", window.windowTitle, window.setWindowTitle)
    for root in dict.fromkeys(roots):
        for widget in root.findChildren(W.QWidget):
            if isinstance(widget, (W.QLabel, W.QAbstractButton)):
                apply(widget, "languageText", widget.text, widget.setText)
            if isinstance(widget, W.QLineEdit):
                apply(widget, "languagePlaceholder", widget.placeholderText, widget.setPlaceholderText)
            if isinstance(widget, W.QSpinBox):
                apply(widget, "languageSuffix", widget.suffix, widget.setSuffix)
            if isinstance(widget, W.QWidget) and widget.toolTip():
                apply(widget, "languageToolTip", widget.toolTip, widget.setToolTip)
            if isinstance(widget, W.QTabWidget):
                for i in range(widget.count()):
                    apply(widget, f"languageTab{i}", lambda: widget.tabText(i), lambda s: widget.setTabText(i, s))
            if isinstance(widget, W.QComboBox):
                if widget is window.tests.saved:
                    continue
                with C.QSignalBlocker(widget):
                    for i in range(widget.count()):
                        apply(widget, f"languageItem{i}", lambda: widget.itemText(i), lambda s: widget.setItemText(i, s))
            if isinstance(widget, W.QTableWidget):
                for i in range(widget.columnCount()):
                    header = widget.horizontalHeaderItem(i)
                    if header is not None:
                        apply(widget, f"languageHeader{i}", header.text, header.setText)

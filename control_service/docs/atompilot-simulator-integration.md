# AtomPilot 对接 WindFreak / DDS 模拟服务

本说明对应 DDSControl 的 `control_service.app --device-manager fake`。
用于 AtomPilot 频率/偏置读写、DDS profile 写入及异常处理联调；服务使用真实 RPyC，
设备状态保存在内存。DDS 网页和 RPyC 共用现有 `ControlHub` 与 `FakeDeviceManager`。

## 1. 启动与连接地址

Windows 可双击仓库根目录的 `start_simulator.cmd`，或在 PowerShell 执行
`./start_simulator.ps1`。默认使用仓库 `.venv`，地址与下述命令一致。
脚本支持 `-PythonPath`、`-WebPort`、`-DdsPort`、`-WindfreakPort`、
`-FakeDevices`、`-FakeComs` 和 `-ConfigDir` 参数。
配置默认保存在仓库 `.simulator-config/`，不依赖系统临时目录，且已加入 Git 忽略规则。
如果自定义目录不可写，启动脚本会提示改用 `-ConfigDir`。

在 DDSControl 仓库根目录运行。已有 Python 虚拟环境需包含 `tornado`、`rpyc`，
测试环境另外安装 `pytest`；fake 模式不需要硬件驱动和 32 位 Python。

```powershell
& .\.venv\Scripts\python.exe -m control_service.app `
    --device-manager fake --fake-devices 0443,0422 `
    --config-dir .\.simulator-config `
    --web-host 127.0.0.1 --web-port 18867 `
    --rpyc-host 127.0.0.1 --rpyc-port 18868 `
    --windfreak-host 127.0.0.1 --windfreak-port 18861 --fake-coms COM8
```

| 入口 | 上述命令的地址 | 用途 |
|---|---|---|
| 网页 / HTTP | `http://127.0.0.1:18867` | 修改参数、设置故障、检查状态 |
| DDS RPyC | `127.0.0.1:18868` | AD9910 ID 为 `0x0443`、`0x0422`，profile 为 0–7 |
| WindFreak RPyC | `127.0.0.1:18861` | 注册端口 `COM8`，可用 `--fake-coms COM8,COM9` 扩展 |

这里的端口由启动命令显式指定；程序裸启动的 DDS/Web 默认端口不同。
DDS 的 `18868` 不提供 RWG 接口。联调计划只包含 `windfreak` 和 `dds`，
不要混入反馈 worker 或 SBG/RWG 调用。本服务不模拟这两个域。

AtomPilot 设备表中相关地址可写为：

```python
devices = {
    "windfreak_420": ("127.0.0.1", 18861, "COM8"),
    "sim_dds_a": ("127.0.0.1", 18868, 0x0443, 1),
    "sim_dds_b": ("127.0.0.1", 18868, 0x0422, 2),
}
```

主机不同则将三个监听 host 改为服务机可用地址，并在 AtomPilot 中填写该地址。
`127.0.0.1` 始终指向客户端所在机器。确保模拟服务端口没有被其他设备服务占用。

## 2. RPyC 接口与状态语义

连接器使用普通 `rpyc.connect`，客户端配置 `allow_pickle=False`；两个模拟服务端也禁用 pickle。
只在连接存活期间访问远端对象和字典，需保留的字段复制为本地值。

| WindFreak 根对象方法 | 参数 / 返回值 |
|---|---|
| `get_setpoint(com)` | 返回设定频率，MHz |
| `get_offset(com)` | 返回偏置，MHz |
| `get_freq(com)` | 正常时返回设定频率 + 偏置，MHz |
| `set_freq(com, value)` | 更新设定频率、保留偏置，返回叠加后的输出频率 |
| `adjust_offset(com, delta)` | 原子累加偏置，返回叠加后的输出频率 |

每个 COM 初值为设定频率 139.81 MHz、偏置 0。输入必须是有限数值且叠加输出为正，
未注册 COM 抛异常。读三个字段是三次调用，没有跨调用的原子快照保证。

DDS 根对象提供 `get_ad9910_service()`，取得的子服务提供：

| 方法 | 单位与行为 |
|---|---|
| `set_frequency(id, profile, value)` | MHz，非负有限数值 |
| `set_amplitude(id, profile, value)` | 满量程幅度分数，0–1；不是功率，不开平方 |
| `set_phase(id, profile, value)` | π 的倍数，有限数值，原样存储 |
| `close()` | 返回 `True`，不清除设备状态 |

正常写入返回 `True`，只改指定设备/profile/字段；显式零有效。
未指定启动配置时，每个 DDS profile 初值为频率、幅度、相位全部为零。
设备不存在、profile 越界或参数校验失败时，三个 setter 返回 `False`。
AtomPilot 当前计划校验对幅度满量程有更严格的限制，联调示例使用 `0.1`，不要用 `1.0`。

断开、重连及关闭子服务都保留内存状态；重启恢复初值。
指定 `--config` 时 DDS 从该配置初始化。没有跨 setter、跨 profile 的事务或自动回滚。
模拟结果只说明接口和内存状态一致，不代表实际射频输出。

## 3. AtomPilot 最小调用示例

先启动上述服务，在能导入 `atompilot` 且安装了 `rpyc` 的 Python 环境运行。
以下显式构造计划，避免引入实验基础表中的其他设备。

```python
import rpyc
from atompilot.adapters import ControlAdapters, ControlPlan
from atompilot.adapters.plan import DdsTone, WindfreakPort, WindfreakTarget

adapter = ControlAdapters(rpyc.connect)
port = WindfreakPort("windfreak_420", ("127.0.0.1", 18861), "COM8")
plan = ControlPlan(
    windfreak=(WindfreakTarget(port, 100.0, 0.1),),
    dds=(
        DdsTone("sim_dds_a", ("127.0.0.1", 18868), 0x0443, 1, 125.5, 0.1, 0.0),
        DdsTone("sim_dds_b", ("127.0.0.1", 18868), 0x0422, 2, 80.0, 0.0, 0.5),
    ),
)
print(adapter.apply_windfreak(plan))
print(adapter.adjust_offset(port, 0.5))
print(adapter.read_windfreak(port))
print(adapter.apply_rf(plan))
```

在 WindFreak 偏置为零且故障全部关闭时，读回应为：
`setpoint_mhz=100.0`、`offset_mhz=0.5`、`cached_freq_mhz=100.5`。
`apply_rf` 成功返回 6 个 `RpcStep`。再次运行时相对调整会继续累加偏置；
需要重复相同场景时，先通过下节管理接口把 offset 设为零。

## 4. 网页和自动化共用的管理接口

- `GET /api/simulation`：读取 `mode`、`windfreak_endpoint`、`ports` 和 `faults`。
- `POST /api/simulation`：部分更新故障或某个 COM 的参数，成功返回完整模拟快照。
- `GET /api/state`：读取现有 DDS 快照；例如
  `devices["0443"]["profiles"][1]` 和 `device_revisions["0443"]`。

模拟管理接口仅在 fake 模式注册。POST 所有字段校验成功才应用，非法输入返回 HTTP 400。
以下示例不使用系统代理访问本机回环地址：

```python
import json
import urllib.request

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def configure(payload):
    request = urllib.request.Request(
        "http://127.0.0.1:18867/api/simulation",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with opener.open(request, timeout=5) as response:
        return json.load(response)

# 准备正常场景；也用于关闭全部故障。
configure({
    "faults": {"windfreak_reply": "normal", "dds_reply": "normal",
               "missing_amplitude": False},
    "windfreak": {"com": "COM8", "setpoint_mhz": 139.81, "offset_mhz": 0.0},
})

# 拒绝后续所有 DDS 三个 setter 的写入。
configure({"faults": {"dds_reply": "false"}})
```

网页的“模拟模式 · AtomPilot 联调”区域提供相同控制。故障全局、持续生效，
只影响对应 RPyC 调用；网页和 HTTP 管理仍可用。没有按次数、设备或 profile 匹配的规则。
每个用例前明确关闭旧故障，避免多个开关叠加导致测试结果混淆。

## 5. 故障验收表

| 设置 / 操作 | 服务行为 | AtomPilot 预期 |
|---|---|---|
| `windfreak_reply: zero / negative / nan` | `get_freq`、`set_freq` 返回 0 / −1 / NaN | `read_windfreak` 拒绝非法读数；`apply_windfreak` 抛 `ControlError` |
| 查询未注册的 `COM404` | 抛出远端异常 | `read_windfreak` 传播异常 |
| `dds_reply: false` | 返回 `False`，不写入 | `apply_rf` 抛 `ControlError` |
| `dds_reply: ok_false` | 返回 `{"ok": false}`，不写入 | `apply_rf` 抛 `ControlError` |
| `dds_reply: error` | 返回 `{"ok": true, "error": "hw_fault"}`，不写入 | 即使 ok 为真，仍必须拒绝回执 |
| `missing_amplitude: true` | 新取得的子服务缺少 `set_amplitude` | 请求包含幅度字段时，当前 profile 写前预检失败；外层为 `ControlError`，原因为 `TypeError` |

WindFreak 非法 `set_freq` 回执发生在内存设定值更新之后，不能把客户端报错当作未写入。
DDS 拒绝模式不改状态或设备版本；已成功写入的早先调用保留。
缺方法只对新子服务对象生效，已取得对象的接口不变；不请求幅度字段的计划不会检查幅度方法。
预检粒度是当前 profile，不保证整批计划尚未执行任何写入。

`apply_*` 失败可读取 `ControlError.steps` 和 `__cause__`；预检失败发生在 setter 调用前，
可能没有失败的 setter 步骤。WindFreak 读取和相对调整不经过同一错误包装层。
相对调整不要在超时后盲目重试，先核对当前偏置。

## 6. 验证与排查

在 DDSControl 根目录运行：

```powershell
$env:ATOMPILOT_SRC = 'C:\ArrayController3\orchestrator\src'
& .\.venv\Scripts\python.exe -m pytest control_service/tests/test_simulation.py -q -rs
```

当前共 5 项测试，覆盖独立进程启动、HTTP 配置、真实 RPyC 读写/重连及
AtomPilot `ControlAdapters` 正常路径与故障拦截。相邻 `orchestrator/src` 存在时自动发现；
否则用 `ATOMPILOT_SRC` 指定。缺少 AtomPilot 时相关测试跳过，不能将跳过当作对接通过。

连接失败先检查服务控制台的实际监听地址和端口；未知设备检查 ID 的进制：
`0443` 配置字符串对应 Python 整数 `0x0443`，不是十进制 `443`。
网页中的 DDS ID 使用小写十六进制字符串，RPyC 示例使用整数。
网页显示内存参数和当前故障；AtomPilot 内部错误从其自身日志、界面或测试报告观察。
本模拟不覆盖硬件驱动、串口、寄存器编码、切换时序或射频物理行为。

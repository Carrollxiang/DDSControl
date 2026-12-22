# AD9910 启动初始化、幅度与 ART 反馈问题汇总

> 后续更新：已按官方源码改造 IO_UPDATE 和确定性启动，并增加独立 RPyC
> `diagnose_register` 接口。以下启动链路与“尚未实施”章节保留为改造前记录；
> 当前行为见 [服务 README](../README.md#生命周期与安全行为)。正常状态仍使用 npy，未上机验收。

记录日期：2026-12-22

- DDSControl：基线 `6b7586e`，另含本次本地未提交的幅度上限修复。
- ART_Oscilloscope-：`master@c6eabe1`，未修改。
- 本文来自启动链路代码审查、离线 RPyC 回环和 `FakeDeviceManager` 验证，**没有在真实
  AD9910 上复测**。当前工作机没有 32 位 Python 和 Analog Devices 驱动目录，不能在这里
  复现 USB 枚举 / 固件下载。

## 1. 症状速查

| 现象 | 直接原因 | 当前状态 |
|---|---|---|
| Python 进程报导入错误、`WinError 193`、`ADIClockEvalError` | 不是 32 位 Python；USB DLL 不在硬编码目录；官方软件占用 USB；不在原父工程包布局 | 环境问题，见第 2、4 节 |
| RPyC / HTTP 连接被拒绝 | 初始化、枚举或启动配置加载抛异常，进程在监听端口之前退出 | 代码现状，尚未加固 |
| RPyC/Web 能连上，但设备列表为空 | `FindHardware` 返回 0 个设备时没有报错，Hub 仍以 `ready` 启动 | 代码现状，尚未加固 |
| 官方软件正常，Python 经常找不到板或输出异常 | `.npy` 镜像已随仓库提交，`AD9910.__init__` 因此跳过固件下载和完整 `reset()` | **最主要风险，尚未改启动代码** |
| 页面 / RPyC 显示改成功，但幅度实际不变（任意值） | CFR2 bit24 `enable_profile_asf` 在芯片里关闭，profile ASF 被芯片忽略 | 现场需把 ASF 打开；代码不会自动改该位 |
| 把 amp 设为 `1.0` 后无输出，切到其他 profile 又恢复 | 旧 `encode_amplitude(1.0)` 按 14 位截断后变成 0 | 已修复为饱和编码，待提交 |
| 幅度较高后 ART 反馈像“卡死”，正负 delta 都不变 | 旧 `adjust_amplitude` 上限 `sqrt(0.2)=0.4472`；host state 为 1.0 时任意小 delta 都被压成 0.4472 | 已去掉旧上限，允许 `[0, 1]`，待提交 |
| ART 频率反馈能发但频率不对 | ART 以 Hz 传 `set_frequency`，DDSControl legacy RPyC 按 MHz 解释 | **两边单位不一致，尚未改 ART** |
| ART 默认配置连不上 | `ART_Oscilloscope-/config/default_config.json` 目标是 18868，而 DDSControl 默认 RPyC 是 3251 | 配置不一致，需要对齐启动参数 |
| ART 升级后反馈出现失败和 5 秒冷却 | ART `9f6e579` 开始尊重远端 `False`，不再把被拒绝的调用当成功 | 行为变化，不是 DDSControl `6b7586e` 改坏了 RPyC |
| 独立仓库直接运行控制服务测试失败 | 测试和部分启动脚本仍使用旧的 `devices.generators.adiclockevals...` 包路径 | 拆分仓库后的既有问题 |

## 2. 启动到初始化的完整链路

### 2.1 启动脚本

[start_web.ps1](../start_web.ps1) 的选择顺序：

1. `AD9910_PYTHON`；
2. `C:\Program Files (x86)\Python310-32\python.exe`；
3. PATH 中的 `python`。

随后检查 `struct.calcsize('P') == 4`（必须 32 位），再检查
`numpy / tornado / rpyc`。

脚本把项目根定位为 `$PSScriptRoot\..\..\..\..`，并要求根目录存在
`devices\__init__.py`。也就是说它仍假设目录是：

```text
<项目根>\devices\generators\adiclockevals\control_service\start_web.ps1
```

在本工作区的独立路径 `C:\ArrayController3\services\DDSControl\control_service` 下，
四层以上是 `C:\`，没有 `C:\devices\__init__.py`，所以这个脚本无法按原样启动。
这也是所有 `from devices.generators...` 导入和测试独立运行时失败的原因。

脚本实际启动参数（默认）：

```text
python -m devices.generators.adiclockevals.control_service.app
    --config-dir devices/generators/adiclockevals/config
    --web-host 0.0.0.0 --web-port 18867
    --rpyc-host 0.0.0.0 --rpyc-port 18868
    --config initial --refclk 1000
```

### 2.2 导入阶段加载 USB DLL

[adiclockeval.py](../../adiclockeval.py) 在模块导入时执行 `WinDLL(...)`：

```text
C:\Program Files (x86)\Analog Devices\USB Eval Board Programmer\ADI_CYUSB_USB4.dll
C:\Program Files (x86)\Analog Devices\USB Eval Board Programmer\adiclockeval.dll
```

注意：仓库根目录自带的 `ADI_CYUSB_USB4.dll` **没有在此处使用**。因此仅把 DLL 放在
仓库里不够，官方软件的 USB 驱动目录必须存在；Python 位数也必须与 32 位 DLL 匹配。
这一步在 import 时失败，还没进入控制服务。

错误码见 `ADIClockEvalError`：

| 错误码 | 含义 |
|---|---|
| `-101` | `ERROR_HW_NO_DEVICES`，没有找到开发板 |
| `-102` | `ERROR_HW_DEVICE_IN_USE`，设备被占用（常见于官方软件未关闭） |
| `-105` | `ERROR_HW_PIPE`，USB 管道异常 |
| `-107` | `ERROR_HW_DRIVER_BUSY`，驱动忙 |

### 2.3 `app.py` 与 `ControlHub.start()`

[app.py](../app.py) 的 `build_components()`：

1. 创建 `ConfigStore(config_dir)`；
2. 将 `--refclk` 和 `--divider-disable` 换算成 `refclk_mhz`、`div2`；
3. 构造真实 `AD9910DeviceManager(refclk_mhz=..., div2=...)`；
4. 如果指定了 `--config`，先 `store.load(args.config)`；
5. `hub.start(boot_config)`。

`hub.start()` 在开始监听 RPyC/Web **之前**同步调用 `self._dm.start(config)`。
异常会一直向上抛出，进程退出，所以现场看到的是端口连接失败，而不是 RPyC 的业务错误。
如果 `--config` 文件不存在或校验失败，同样会在启动端口之前失败。

### 2.4 `AD9910DeviceManager.start()`

[device_manager.py](../device_manager.py) 的 `start()` 顺序：

1. `_closed = False`；
2. `_apply_clock()`：调用 `wrapper.configure_clock()`，在首次启动尚无设备时只更新类变量；
3. `ids = wrapper.inits()`：枚举 USB 并构造所有 `AD9910` 实例；
4. 清空 `self._devices`，逐板：
   - `AD9910.get("AD9910", sn_int)`；
   - `_apply_device_clock()`：调用 `wrapper.apply_clock(sn)`，**只重写 CFR3** 并产生
     IO_UPDATE 脉冲；
   - `_read_device_state(dev)`：从 `dev.status` 和各 profile 的 `value` 生成 host state；
5. 如果存在启动配置，调用 `load_config(config)`，对配置里的每个设备再调用
   `apply_parameters()`：写 active profile、CFR2 的 ASF 位、CFR1 的 sine out 位以及
   profiles。

注意：`wrapper.inits()` 内部是：

```text
AD9910.inits()
  -> cls.deletes()        # 只删除当前进程注册表里的对象
  -> FindHardware(...)    # VID 0x0456 / PID 0xEE25
  -> GetHardwareHandles()
  -> 每块板构造 AD9910 实例
```

如果 `FindHardware` 返回 0，循环不会执行，`wrapper.inits()` 返回空列表；上层没有
“至少发现一块板”的断言，仍会以 `devices={}`、`status=ready` 继续启动服务。

### 2.5 `AD9910.__init__()` 的关键分支

[ad9910.py](../../ad9910.py)：

```python
def __init__(self):
    ...
    if not os.path.isfile(path):     # path = config/AD9910_<SN>.npy
        self.download_firmware(
            r"C:\Program Files (x86)\Analog Devices\AD9910 Evaluation Software\AD9910FWNR.hex")
        self.reset()
```

仓库 `config/` 下已经提交了六块板的镜像：

- `AD9910_0003.npy`
- `AD9910_0443.npy`
- `AD9910_0666.npy`
- `AD9910_0723.npy`
- `AD9910_0A21.npy`
- `AD9910_4008.npy`

因此正常启动时 `if` 为假：**不下载 FX2 固件，也不做完整 reset**。`.npy` 文件存在
只能说明“以前某次运行留下过软件镜像”，不能说明当前开发板已经完成 USB 固件加载、
芯片已复位或寄存器没有被官方软件改过。

### 2.6 `apply_clock()` 不是完整 reset

[ad9910.py](../../ad9910.py) 的 `apply_clock()` 只做：

```python
self.spi_write(2, cfr3)   # CFR3
self.update()             # IO_UPDATE 0 -> 1 -> 0
```

它不会重写 CFR1、CFR2 或 8 个 profile。之前的时钟修复文档已经说明
`apply_clock()` 会在每块板启动时执行，用于纠正残留的 CFR3 分频设置；但那不是完整
初始化。开发板掉电、官方软件退出后留下的 CFR2 ASF 位、sine out 位、profile 数据等，
在不带 `--config` 启动时都不会被恢复。

### 2.7 `spi_read()` 读的是镜像，不是硬件

[ad9910.py](../../ad9910.py) 的 `spi_read()` 把硬件 SPI 读取代码注释掉了，当前实现：

```python
path = os.path.join(self.config_dir, "%s_%s.npy" % (self.model, self.serial_number))
return int(numpy.load(path)[reg])
```

`status`、`enable_profile_asf`、profile 的 freq/phase/amp 都来自这里。于是：

- 页面、`/api/state`、ART 看到的“状态”是 host applied state / 软件镜像；
- 官方软件修改芯片后，Python 可能仍显示旧值；
- 写入驱动调用成功但芯片忽略了某寄存器（例如 ASF 关闭）时，页面仍会显示新值。

### 2.8 真正的启动配置 `initial.json`

`start_web.ps1` 带 `--config initial`。仓库 `config/initial.json` 包含六块已枚举
设备的完整字段（`enable_profile_asf: true` 等），因此它会比 README 中不带
`--config` 的手工启动多写一遍 CFR1/CFR2 和 profiles，也能掩盖一部分残留状态。
如果使用 README 的：

```text
python -m devices.generators.adiclockevals.control_service.app --config-dir ...
```

则只有 `apply_clock()` 的 CFR3 写入和启动时镜像读取，CFR2 ASF、sine out、profile
都不会被重写。

## 3. 为什么官方软件正常，Python 却经常不行

1. 官方评估软件启动时会重新下载 FX2 固件、复位并完整配置 CFR1/CFR2/CFR3 和各
   profile。Python 因为仓库自带 `.npy`，跳过 `download_firmware()` 和 `reset()`。
   开发板掉电后或官方软件占用/改写后，Python 的“镜像初始化”假设就不成立。
2. 官方软件可能在运行时占用 USB 设备；Python 的 `FindHardware/GetHardwareHandles`
   可能得到 `-102 ERROR_HW_DEVICE_IN_USE` 或枚举不到。
3. Python 的 `spi_read()` 不读硬件，无法发现芯片真实寄存器与镜像不一致。
4. 服务启动期间硬件初始化异常会阻止 RPyC/Web 监听；官方软件不依赖这些 Python
   初始化步骤。
5. 当前独立仓库的路径、Python 位数、硬编码驱动 DLL、固件 HEX 路径都与原父工程
   环境强耦合，换一个入口（直接 python / 旧位置 / 新位置）行为就会不同。

## 4. 幅度和 RPyC 问题

### 4.1 `amp=1.0` 截断为 0

旧 `AD9910Profile.encode_amplitude()`：

```python
asf = round(amp * 0x4000)
return 0x3FFF & asf
```

`amp=1.0` 得到 `0x4000`，与 `0x3FFF` 后变成 0。现在改为饱和：

```python
return max(0, min(asf, 0x3FFF))
```

已验证：`0 -> 0x0000`、`0.5 -> 0x2000`、`1.0 -> 0x3FFF`、`1.2 -> 0x3FFF`。
这同时修复 `AD9910Profile.amplitude` setter、`encode_single_tone` 等所有调用者。

### 4.2 RPyC `adjust_amplitude` 的旧 `sqrt(0.2)` 上限

旧 [rpyc_service.py](../rpyc_service.py) 的 `_ADJUST_AMP_MAX = sqrt(0.2) = 0.4472`。
当 host state 的 amp 是 1.0（例如 ART 先调 `set_amplitude(1.0)`）时：

```python
new_amp = min(1.0 + delta, 0.4472)  # 任意小 delta 都是 0.4472
```

反馈的正负 delta 全部被压成同一个值，看起来就是反馈无响应。现已改为
`_ADJUST_AMP_MAX = 1.0`，并同步改了文档、单测和另外三个旧 RPyC / worker
实现里的 `0.4472` 上限：

- `control_service/rpyc_service.py`
- `AD9910_rpyc/ad9910_rpyc_service.py`
- `AD9910_RPC/device_worker_manager.py`
- `AD9910_RPC/ad9910_rpc_service.py`

未改动已停用的旧 TCP 脚本 `ad9910_server.py`、`new_ad9910_server.py`。

### 4.3 Profile 幅度使能位

如果 amp 不是 1.0 仍然完全无反应，先看 DDSControl 页面 **“Profile 幅度使能”**
对应的 `enable_profile_asf`。它控制 CFR2 bit24：

- 关闭时芯片忽略 profile 里的 ASF，输出幅度不随 amp 改变；
- DDSControl 仍会更新 host state 并返回成功；
- 切 profile 会切频率，所以看起来像“切 profile 有反应”。

可通过页面勾选或新 RPyC 接口：

```python
svc.update_parameters(device_id, {"enable_profile_asf": True})
```

`start_web.ps1 --config initial` 会写这个字段；README 中直接启动且不带 `--config`
则不会写。

## 5. ART_Oscilloscope- 侧接口核对

### 5.1 `6b7586e` 没有改 RPyC 写入方法

`git diff 1a43e58 6b7586e -- control_service/rpyc_service.py control_service/device_manager.py
control_service/app.py` 为空。该提交改的是：

- Web 快照删除 `revision`，改成 `device_revisions[id]`；
- Web 提交字段 `baseRevision` 改成 `baseDeviceRevision`；
- Web 前端草稿和编辑状态。

ART 的 `Ad9910Sender` 只调用 `get_ad9910_service()` 下的
`set_frequency / set_amplitude / adjust_amplitude`，不读快照 `revision`，因此不受
这次快照结构变化影响。真实 RPyC 回环（ART `FeedbackWorker` → DDSControl `6b7586e`
加 `FakeDeviceManager`）中三次 `adjust_delta` 均成功，amp 和 device_revisions 都更新。
**把 DDSControl 回退到 `1a43e58` 不会改变 ART 的 RPyC 调用语义。**

### 5.2 已知不一致

| 项目 | ART | DDSControl |
|---|---|---|
| `set_frequency` 单位 | `ART_Oscilloscope-/scope/io/ad9910_sender.py` 以 Hz 传，范围 0~400e6 | [rpyc_service.py](../rpyc_service.py) 按 MHz 解释并直接写入 profiles |
| 默认目标端口 | `ART_Oscilloscope-/config/default_config.json` `192.168.1.20:18868` | app 默认 `0.0.0.0:3251`；`start_web.ps1` 才监听 18868 |
| `set_amplitude` | 满量程 0~1 | 满量程 0~1，一致 |
| `adjust_amplitude` | delta 增量，默认 `mode="amplitude"` | 增量，现已 clamp `[0,1]` |
| RPyC flags | `allow_public_attrs/allow_pickle/allow_all_attrs` | 相同 |

ART 传 `100e6` Hz 时，DDSControl 会按 `100000000 MHz` 编码。以 500 MHz SYSCLK 为例
`ftw = round(100e6 / 500 * 2^32) & 0xFFFFFFFF = 0`，输出变成 0 Hz 但仍可能返回
`True`。该问题只影响 ART 的 `mode="frequency"` 或显式 `set_frequency`；默认
`mode="amplitude"` 只走 `adjust_amplitude`，不受单位影响。

### 5.3 ART `9f6e579` 的行为变化

时间：`6b7586e` 2026-12-03 22:16:44，ART `9f6e579` 22:18:29。
ART 该提交开始检查远端返回的布尔值：服务端返回 `False` 时 `Ad9910Sender` 返回失败，
`FeedbackWorker` 进入 5 秒冷却；在此之前忽略返回值，看起来像“发送成功”。
因此排查时先看 DDSControl 日志 `RPyC apply 失败 device=... updates=...`，不要只凭
ART 显示判断。

## 6. 现场排查顺序

1. 关闭官方评估软件，并确认没有残留进程占用 USB。
2. 用 `start_web.ps1` 或确认 32 位 Python；确认两个 DLL 和
   `AD9910FWNR.hex` 的硬编码路径存在；确认运行目录是原父工程包布局。
3. 看启动控制台第一条异常：
   - `ImportError / WinError 193`：路径或 32/64 位；
   - `ADIClockEvalError -101/-102/-105/-107`：USB 枚举、占用或驱动；
   - 配置 `not_found`：`--config` 名称或 `--config-dir` 不对；
   - 其它异常：`build_components()` / `hub.start()` 未完成，RPyC/Web 不会监听。
4. 能连 RPyC 后先 `snap = svc.get_state_snapshot(); print(snap["devices"].keys())`：
   空表示枚举 0 块板；确认设备 ID 在不在列表里。
5. 看实际输出用频谱仪或官方软件，不能只看页面：页面是 host applied state / `.npy`
   镜像，不是硬件回读。
6. 若怀疑 `.npy` 残留：把对应 `config/AD9910_<SN>.npy` 临时移出 `config/` 后重启
   服务，迫使 `__init__` 走 `download_firmware()` + `reset()`。这是有破坏性的
   操作（可能改变输出），先确保安全并备份。之后即使恢复可用，也要记住根因仍然是
   启动代码依赖镜像文件，而不是一次性文件损坏。
7. 检查 amp 时先确认 `enable_profile_asf`，再确认软件版本是否包含本次 `amp=1.0`
   饱和与 `[0,1]` 上限修复。
8. ART 联调时确认目标端口、设备 ID、IP 与 DDSControl 实际 `services.rpyc` 一致；
   频率反馈确认双方单位后再判定控制问题。

## 7. 尚未实施的启动加固（建议）

以下是为了解决“Python 连不上/改参数没用、官方正常”的根源，**目前还未改代码**：

1. 不再用 `.npy` 是否存在作为固件下载和完整 `reset()` 的开关。可以增加显式的
   `--reinit-hardware` 或启动时总是重新下载固件 + 复位，至少应在开发板断电/首次
   连接/官方软件使用后强制初始化。
2. 复位后完整重写 CFR1、CFR2、CFR3 及所有 profiles，而不是只写 CFR3；启动配置
   最好覆盖所有已枚举设备。
3. `wrapper.inits()` 返回空列表时明确报错并保持未就绪，不要以 `devices={}` 继续
   启动 RPyC/Web。
4. USB 枚举和设备被占用时增加有限重试、退避和明确错误码日志；避免初始化异常直接
   让服务没有任何入口。
5. 关键寄存器（CFR2 ASF、CFR3、profile）尽可能做真实硬件 readback；若硬件/驱动
   版本不支持可靠读取，在状态和文档中明确 `host_applied` 而不是芯片实际值。
6. 将 `start_web.ps1` 和全部 `devices.generators...` 导入从“依赖原父工程目录结构”
   改为独立仓库可运行，或明确在 README 中写清部署目录要求。

## 8. 本次已修改和验证的内容

已改的文件：

- `control_service/rpyc_service.py`：`_ADJUST_AMP_MAX = 1.0`，`adjust_amplitude`
  clamp `[0,1]`；移除 `math` 导入。
- `ad9910.py`：`encode_amplitude()` 饱和到 `0x3FFF`，修复 `amp=1.0 -> 0`。
- `control_service/tests/test_rpyc.py`：覆盖 `set_amplitude(1.0)`、从 1.0 负向调整到
  0.9、上限 1.0、下限 0.0。
- `control_service/README.md`：RPyC 幅度上限说明改为 `[0, 1]`。
- `AD9910_rpyc/ad9910_rpyc_service.py`、`AD9910_RPC/device_worker_manager.py`、
  `AD9910_RPC/ad9910_rpc_service.py`：旧 `0.4472 / sqrt(0.5)` 上限改 `1.0`。

离线验证：

- `ad9910.py` 纯函数替身验证 `encode_amplitude(1.0) == 0x3FFF`、
  `encode_amplitude(1.2) == 0x3FFF`、`encode_amplitude(0.5) == 0x2000`。
- 临时补齐原父工程包布局后 `test_rpyc.py` 17 passed；control_service 全量套件
  166 passed、3 skipped，其余 `test_device_manager` 因独立仓库缺少
  `devices.generators.generator` 等原父工程模块而在收集/真实适配层替身处失败，与
  幅度修改无关。
- 以上均未连接真实 AD9910，不能代替现场 USB、固件和 RF 输出验收。

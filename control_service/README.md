# AD9910 统一控制服务

用 Python 完全替代 LabVIEW（`AD9910.vi`）的 AD9910 控制服务：同一台电脑上的多块
AD9910 评估板，通过**网页**与 **RPyC** 两个入口统一控制。

```
Browser --HTTP/WS--> Tornado Web ----> ControlHub ----> FIFO 队列
RPyC client -------> RPyC 服务线程 ---> ControlHub ----> FIFO 队列
                                                      |
                                                      v
                                             唯一硬件 worker 线程
                                                      |
                                                      v
                                          DeviceManager -> AD9910 硬件
```

核心原则：

- 浏览器和 RPyC **不直接操作硬件**；所有写操作进入同一个有界 FIFO（容量 256）。
- 只有一个 worker 线程持有并访问设备连接。
- 查询直接读取线程安全的状态快照（`applied state`，标注 `host_applied`，
  不是硬件回读）。
- 每个成功写命令只提交一次状态，仅递增受影响 DDS 的 `device_revisions[id]`；
  参数校验失败、版本冲突、硬件失败不提交成功版本。没有全局 revision。
- 页面编辑使用目标 DDS 的 `baseDeviceRevision` 检测冲突；不同 DDS 互不影响。
  同一 DDS 的所有 profile 与设备设置共用一个版本，仍可能发生真实冲突。

## 快速启动

```bash
# 真实硬件
python -m devices.generators.adiclockevals.control_service.app \
    --config-dir devices/generators/adiclockevals/config

# 无硬件演示（内存模拟设备 0443/0422）
python -m devices.generators.adiclockevals.control_service.app \
    --config-dir temp/cfg --device-manager fake
```

打开 <http://127.0.0.1:8080/> 即可使用网页控制台。

### AtomPilot 无硬件联调

完整交接说明见 [AtomPilot 模拟服务对接文档](docs/atompilot-simulator-integration.md)。

Windows 可直接双击仓库根目录的 `start_simulator.cmd`，或从 PowerShell 运行
`./start_simulator.ps1`。脚本使用根目录 `.venv/Scripts/python.exe`，固定启动 fake 模式，
网页为 `http://127.0.0.1:18867/`、DDS 为 `18868`、WindFreak 为 `18861`。
使用 Ctrl+C 停止。可通过参数指定 Python、端口、设备和 COM：

配置默认保存在仓库根目录 `.simulator-config/`（已加入 Git 忽略规则），启动前检查目录可写。
也可通过 `-ConfigDir` 指定其他可写目录。

```powershell
.\start_simulator.ps1 -PythonPath 'C:\Python311\python.exe' -WebPort 28867 -DdsPort 28868 -WindfreakPort 28861 -FakeDevices '0443,0422' -FakeComs 'COM8,COM9'
```

在当前独立仓库根目录（`DDSControl`）运行；fake 模式不需要 USB 驱动或 32 位 Python：

```powershell
& .\.venv\Scripts\python.exe -m control_service.app `
    --device-manager fake --fake-devices 0443,0422 `
    --config-dir .\.simulator-config `
    --web-host 127.0.0.1 --web-port 18867 `
    --rpyc-host 127.0.0.1 --rpyc-port 18868 `
    --windfreak-host 127.0.0.1 --windfreak-port 18861 --fake-coms COM8
```

如需准备环境，可先用 Python 虚拟环境安装 `tornado`、`rpyc`；运行测试还需 `pytest`。
打开 <http://127.0.0.1:18867/>，原 DDS 面板编辑 fake 设备，新增模拟区域编辑
WindFreak 设定频率/偏置及全局故障选项。AtomPilot 的 DDS 地址指向
`127.0.0.1:18868`（ID 为 `0x0443` 或 `0x0422`，profile 为 0–7），WindFreak
地址指向 `127.0.0.1:18861`、`COM8`。多 COM 使用 `--fake-coms COM8,COM9`。

- WindFreak 初值为 139.81 MHz、offset 为 0；输出为设定值加 offset。
  `set_freq` 保留 offset；`adjust_offset` 原子地累加 offset，返回更新后的输出频率。
  未注册 COM 抛异常；普通参数必须有限且叠加输出为正。
- WindFreak 故障影响 `get_freq` 和 `set_freq` 的返回值（0、−1 或 NaN）。
  `set_freq` 先更新状态再返回故障值，网页始终显示真实内存状态。
- DDS 三个 setter 的拒绝模式为 `False`、`{"ok": false}`、
  `{"ok": true, "error": "hw_fault"}`；均不改状态、不增加设备版本。
- 缺少 `set_amplitude` 在下一次 `get_ad9910_service()` 时生效；已取得的
  子服务接口保持不变。AtomPilot 预检失败时，当前 profile 不会写入。
  后续 setter 被拒绝时，之前已成功的写入保留。
- 故障持续生效，直到手动关闭；仅影响 RPyC，网页管理仍可操作。
  两个 RPyC 模拟入口均禁用 pickle。状态跨连接保留，`close()` 不清设备状态；
  重启恢复初值（指定 `--config` 时 DDS 从该配置初始化）。普通日志记录模拟调用。
- 模拟控制接口仅在 fake 模式注册。真实硬件模式保留原有行为。

自动化脚本与网页共用 `GET /api/simulation` 和 `POST /api/simulation`。
POST 支持部分更新，所有字段校验通过后才应用；故障选项为：

```json
{
  "faults": {
    "windfreak_reply": "normal",
    "dds_reply": "false",
    "missing_amplitude": false
  },
  "windfreak": {"com": "COM8", "setpoint_mhz": 139.81, "offset_mhz": 0.25}
}
```

`windfreak_reply` 可选 `normal/zero/negative/nan`，`dds_reply` 可选
`normal/false/ok_false/error`。通过原有 `GET /api/state` 检查 DDS 状态。
模拟网页展示参数和当前故障，AtomPilot 的错误通过其自身界面、日志或测试结果观察。

```powershell
& .\.venv\Scripts\python.exe -m pytest control_service/tests/test_simulation.py -q
```

测试通过真实回环 RPyC（禁用 pickle）核对读写和故障，同时验证 HTTP 配置。
若存在相邻 `orchestrator/src`，还会直接调用 AtomPilot `ControlAdapters` 验收；
也可通过 `ATOMPILOT_SRC` 指定路径。缺少 AtomPilot 时该项明确跳过。

### 网页外观

控制台采用哑光仪器面板样式，左侧集中显示设备选择、名称、当前 Profile、输出使能与时钟，
右侧显示 8 组 Profile 参数。当前 Profile 以橙色行标记显示；顶部左侧常显 Web 与 RPyC
可连接 IP/主机名及端口，仍按服务状态快照计算（通配监听地址使用浏览器当前主机名）。
右上角可切换暖灰浅色与石墨深色，切换仅影响外观，刷新后恢复浅色。
配置加载、保存与覆盖确认、搜索数值、Enter 提交、方向键按位调节及约 10 Hz 合并、
清除输出确认和状态推送继续保留。ready/applying 时可编辑，硬件访问仍串行执行；
断线、故障或停止时禁止编辑。未提交输入跨推送和设备切换保存。
页面显示的是 host applied state，不代表硬件回读或 RF 实测。

### 命令行参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--config-dir` | （必填） | 配置目录，只允许读取其直属 `.json` |
| `--web-host` / `--web-port` | `127.0.0.1` / `8080` | Web 服务监听 |
| `--rpyc-host` / `--rpyc-port` | `0.0.0.0` / `3251` | RPyC 服务监听（沿用旧端口） |
| `--config` | 无 | 启动时自动加载的配置名 |
| `--refclk` | `1000` | 外部参考时钟 REF_CLK（MHz），对应官方软件 External Clock |
| `--divider-disable` | 不启用 | 旁路 REFCLK ÷2 分频器（对应官方软件勾选 Divider Disable）；不勾时 SYSCLK = REF_CLK/2，见下文 |
| `--exit-behavior` | `keep` | `keep` 退出保持输出；`clear` 退出前清输出 |
| `--fault-action` | `keep` | `keep` 故障只标记 fault；`clear` 故障后尝试清输出 |
| `--device-manager` | `real` | `real` 真实硬件；`fake` 内存模拟（演示/测试） |
| `--fake-devices` | `0443,0422` | fake 模式下模拟的设备 id |

## HTTP API

| 接口 | 说明 |
|---|---|
| `GET /api/state` | 状态快照（status/device_revisions/services/devices/last_error） |
| `GET /api/configs` | 现有配置名列表 |
| `POST /api/config/select` | `{"name": "..."}` 加载配置 |
| `POST /api/configs` | `{"name": "..."}` 保存**当前 applied state** 为配置；`?overwrite=true` 或 body `overwrite:true` 二次确认覆盖 |
| `POST /api/devices/{id}/parameters:batch` | `{"baseDeviceRevision": n, "parameters": {...}}` 批量应用参数；`force:true` 忽略冲突 |
| `POST /api/devices/{id}/outputs:clear` | 清除输出（所有 profile 幅度置 0，频率/相位保留） |
| `WS /ws` | 状态变更实时推送 |

错误码：`400` 参数/格式错误；`409` 版本冲突、故障状态、文件已存在；
`503` 命令队列满、服务未就绪；`500` 内部错误。

### 设备版本与接口迁移

状态中的 `device_revisions` 是 `{设备ID: 非负整数}`，启动时每台 DDS 为 0。
参数写入（含相同值写入）或清输出成功后，仅目标 DDS +1；配置加载成功后，实际涉及且
已枚举的 DDS 各 +1。保存配置不改变版本，版本不写入配置文件。

参数写入成功回执包含 `device_id`、`device_revision` 和 `parameters`；版本冲突返回
409，包含 `device_id`、`expected_device_revision`、`current_device_revision`。
版本检查在唯一硬件 worker 中、硬件调用前执行。

这是一次 Web API 变更：删除快照顶层 `revision`，旧请求字段 `baseRevision` 返回 400，
请将调用方改为 `baseDeviceRevision` 并读取对应 DDS 的版本。既有 RPyC 写方法签名与
返回约定保持不变，读取状态的客户端需适配新快照结构。更新后重启服务并刷新网页。

WebSocket 连接内按接收顺序更新服务状态，DDS 数据按各自版本合并；HTTP 回包只合并
设备数据，不覆盖服务状态。新连接首帧完整替换状态，允许服务重启后版本归零；断线
保留本地输入、停止排队命令，重连后需用户明确重试结果未知或冲突的提交。

### 参数结构（`parameters`）

```json
{
  "name": "780_Pushout",
  "active_profile": 1,
  "enable_profile_asf": true,
  "enable_sine_out": false,
  "profiles": [
    {"freq": 218.0, "phase": 0.0, "amp": 0.2},
    null, null, null, null, null, null, null
  ]
}
```

- `freq`：MHz；`phase`：π 单位；`amp`：满量程分数（0~1）。
- `profiles` 恒为长度 8 的数组，`null` 表示该 profile 不修改；
  提交只发送真正编辑的字段（服务端与编辑过的 profile 合并）。

## RPyC 接口（:3251）

兼容既有客户端（方法名与返回结构不变）：

```python
import rpyc
conn = rpyc.connect("192.168.1.20", 3251, config={
    "allow_public_attrs": True, "allow_pickle": True, "allow_all_attrs": True})
svc = conn.root.get_ad9910_service()
svc.set_frequency(0x0443, 1, 218.0)    # -> True/False
svc.set_amplitude(0x0443, 1, 0.2)      # -> True/False
svc.adjust_amplitude(0x0443, 1, 0.05)  # -> True/False（clamp 到 [0, 1]）
svc.set_phase(0x0443, 2, 0.25)         # -> True/False
svc.close()                            # -> True
```

新增接口（同一服务对象）：

```python
svc.get_state_snapshot()                       # 状态快照 dict
svc.get_device_info("0443")                   # 设备参数或 None
svc.update_parameters("0443", {...})          # 提交并同步等待（异常向客户端传播）
svc.update_parameters_batch({"0443": {...}})  # {device_id: result}
svc.load_config({...})                        # 加载配置（payload 为配置 JSON）
svc.clear_outputs("0443")                     # 清除输出
```

连接/断开打印带时区日志：

```
[2026-08-05T10:20:31+08:00] RPyC connected peer=192.168.1.20:53124
[2026-08-05T10:25:17+08:00] RPyC disconnected peer=192.168.1.20:53124
```

> 旧 TCP 字符串协议（:50007/:50107）与 sipyco（:3250）已停用，请迁移到本服务。

> **安全说明**：为兼容旧客户端，RPyC 沿用了 `allow_pickle`/`allow_all_attrs`
> 配置，且默认监听 `0.0.0.0:3251`。同一局域网内的任意客户端可发起 RPC（含
> pickle 反序列化）。请仅在可信网络使用，或通过防火墙限制 3251 端口访问；
> 如需仅本机使用，可加 `--rpyc-host 127.0.0.1`。

## 配置格式（JSON，`--config-dir` 直属）

```json
{
  "format_version": 1,
  "name": "my-config",
  "device_info": {
    "0443": {
      "name": "780_Pushout",
      "active_profile": 1,
      "enable_profile_asf": true,
      "enable_sine_out": false,
      "profiles": [{"freq": 0.0, "phase": 0.0, "amp": 0.0}, null, null, null, null, null, null, null]
    }
  }
}
```

- `device_id` 为小写 hex（USB 序列号）。
- 只允许访问配置目录直属 `.json`；禁止绝对路径、`../`、符号链接。
- 保存采用临时文件 + 原子替换；已存在默认 `409`，页面二次确认后覆盖。
- 保存的是 **applied state**（不含页面暂存值），且不改变设备状态与设备版本。
- `fault` / `applying` / 状态不可信时拒绝保存。

### 旧 ini 导入

```python
from devices.generators.adiclockevals.control_service.import_ini import import_ini_file
from devices.generators.adiclockevals.control_service.config_store import ConfigStore

store = ConfigStore("config")
cfg = import_ini_file("config/2024-04-19-193447_AD9910_Monitor_10Gs.ini")
store.save(cfg, overwrite=False)
```

旧 ini 中幅度为功率 mW（= 幅度分数²），导入时自动 `sqrt` 转回分数；频率（MHz）
与相位（π）原样保留。

## 前端

原生 HTML/CSS/JavaScript，无构建工具。功能：

- 服务状态 / 当前 DDS 版本 / Web/RPyC 地址 / 当前配置
- 设备（板卡）切换、参数表格（8 profile × 频率/相位/幅度）、搜索过滤
- 本地暂存编辑：数值显示最多 **6 位有效数字**，内部与提交保留完整浮点精度，
  只提交用户真正编辑的字段
- 基于编辑开始时的设备版本检测冲突；只提交编辑字段。同一 DDS 的网页请求顺序提交，
  方向键在约 100 ms 窗口内合并。成功回执仅清除对应提交的草稿，保留期间新增的输入。
- 冲突或失败后保留输入并停止该 DDS 的自动续发；“按最新版本重试待提交项”明确采用
  最新设备版本再次检查提交（不使用 force）；也可放弃当前 DDS 输入，恢复已应用值。
  仅键入而未按 Enter 的其他字段仍不会自动写入。
- 清除输出
- 配置加载、保存（二次确认覆盖）

## 时钟：REF_CLK 与 SYSCLK（重要）

> 完整复盘与排查过程见 [docs/ad9910-clock-refclk-sysclk.md](docs/ad9910-clock-refclk-sysclk.md)。
>
> 启动初始化、Python 连不上/改参无效、幅度上限与 ART 接口问题汇总见
> [docs/ad9910-startup-and-amplitude-troubleshooting.md](docs/ad9910-startup-and-amplitude-troubleshooting.md)。

外部参考时钟和芯片内部时钟是**两个不同的量**，软件不再用单一 "SYSCLK" 参数，
而是把两者分开配置，SYSCLK 由它们推导——与 ADI 官方评估软件的三项设置一一对应：

| 官方评估软件 | 本服务参数 | 本实验室设置 |
|---|---|---|
| **External Clock** | `--refclk 1000` | 1000 MHz（J1 SMA 外部参考） |
| **Divider Disable**（勾选 = 旁路 ÷2） | `--divider-disable` | **不勾选**（÷2 使能） |
| **System Clock** | 自动推导 | **500 MHz** |

```
SYSCLK = REF_CLK / (2 if REFCLK ÷2 使能 else 1)   # REFCLK PLL 关闭时
ftw    = round(freq / SYSCLK * 2**32)            # 所有频率都按 SYSCLK 编码
```

`reset()` 按该配置写 CFR3 并给出 IO_UPDATE 上升沿确保真正锁存：

- ÷2 使能（默认）→ `CFR3 = 0x1F3F4000`，SYSCLK = REF_CLK / 2 = 500 MHz
- `--divider-disable` → `CFR3 = 0x1F3FC000`，SYSCLK = REF_CLK = 1000 MHz

> **服务启动时会逐板重写 CFR3。** 寄存器镜像 `.npy` 已存在时 `AD9910.__init__`
> 会跳过 `reset()`（否则每次启动都要重下载固件），因此
> `AD9910DeviceManager.start()` 在枚举后对每块板调用 `apply_clock()`，控制台打印
> `设备 4008 时钟寄存器已重写: CFR3=0x1f3f4000 ...`。这样即使某块板的芯片被官方
> 软件或旧版本配成"旁路 ÷2"（会停振、无输出），重启服务即自动纠正。

> 本机实测：勾选 Divider Disable（1 GHz 直入）会让 DDS **完全停止输出**，所以
> 默认不旁路 ÷2。

页面右上角显示 `REF_CLK 1000 MHz → SYSCLK 500 MHz`（悬停可看 ÷2 状态）。若显示
`—`，说明是旧进程或浏览器缓存了旧脚本：重启服务并 `Ctrl+F5` 强刷。

不经本服务的其它入口可用环境变量：`AD9910_REFCLK=1000`、
`AD9910_DIVIDER_DISABLE=1`（勾选 Divider Disable 时才用）。

验证方法：网页设 100 MHz，频谱仪应读到 100 MHz。若读到 50 MHz，说明软件使用的
SYSCLK 是实际的 2 倍；若读到 200 MHz 则相反——前者把 `--refclk` 减半或勾
`--divider-disable`，后者改回默认。

## 生命周期与安全行为

启动现在不再根据 `.npy` 是否存在跳过硬件初始化：每块板先加载并校验镜像、下载现有
`AD9910FWNR.hex`，配置 GPIO/AutoCSB、产生明确 MASTER_RESET，再写 CFR1/2/3、
AUX_DAC 和全部八个单音 profile。仅恢复镜像中的 sine/profile ASF 选项和 profile
原始字；RAM/OSK/power-down/DRG 等残留模式不会恢复。没有镜像时 profile 全部置零。
启动选择 profile0，再由启动配置覆盖；无设备时启动报错。**重启服务会短暂中断输出**。
镜像中的原始 FTW 不猜测重编码；更换参考时钟/分频设置后应加载以 MHz 表示的启动配置。

IO_UPDATE 统一使用保留 Port E 其它位的低→高→低脉冲。正常镜像读取与 profile 写入
不再为了访问某个地址而临时切换实际输出 profile。

### 独立硬件回读诊断

正常状态、页面和 `spi_read()` 继续读取 `.npy`，硬件回读不会自动参与初始化或反馈。
可通过 RPyC 显式诊断（连接参数与现有客户端相同）：

```python
svc = conn.root.get_ad9910_service()
result = svc.diagnose_register(0x0443, 0x02)  # 先检查 CFR3
print(dict(result))
```

诊断进入唯一硬件 worker，与写命令串行执行，不改变正常状态或设备版本。结果含
`raw_hex`、`decoded_candidate`、`mirror_value`、`matches_mirror`；`ok` 只表示读取与
候选解码是否完成，`verified` 始终为 `False`，不能据此认定硬件真实状态已可靠验证。
底层 DLL 返回格式尚待上机确认，候选解码沿用原注释代码，不直接套用旧 VB 的 GPIF 格式。

支持 0x00–0x04、0x07–0x15；不读取 RAM、保留地址或旧版 ID 地址。
`four_wire=False` 为默认 SDIO 双向读取；只有芯片已配置为分离 SDO 模式时才传 `True`，
该选项不会自动修改 CFR1。**读取 0x0E–0x15 会临时切换实际输出 profile 并等待约
550 ms**，随后恢复端口；正式实验期间优先只诊断 CFR 寄存器。
普通读取失败返回 `ok=False`，GPIO 恢复失败则进入既有硬件故障处理。

无需 ADI DLL 的底层/诊断回归可在独立仓库运行：`python -m pytest tests/ -q`。
现场仍需验证冷启动、服务重启、官方软件切换后启动，以及非零 active profile 的更新。

- 服务退出（Ctrl+C / SIGTERM）：停收新命令 → 等待当前命令结束 → 关闭设备；
  **默认不复位硬件、保持当前输出**（`--exit-behavior clear` 可改为先清输出）。
- 严重硬件故障：进入 `fault`，标记 `state_valid=false` 并记录 `last_error`；
  **默认不动输出**，故障期间拒绝写命令、允许查询（`--fault-action clear` 可改为
  故障后尝试清输出）。
- 关闭浏览器不会关闭设备输出。

## 测试

```bash
python -m pytest devices/generators/adiclockevals/control_service/tests/ -q
node --check devices/generators/adiclockevals/control_service/static/app.js
```

测试全部使用 `FakeDeviceManager`，无需真实硬件与 ADI DLL。
覆盖：适配层/参数校验、ControlHub（FIFO、唯一 worker、设备版本、状态机、busy/fault）、
RPyC（旧接口兼容/新接口/日志）、Web（HTTP/WS/错误码/静态资源）、
配置管理（路径安全/原子写/覆盖/ini 导入）、端到端跨接口流程。

## 目录结构

```
control_service/
  app.py            # 主入口（命令行参数、双服务启动、优雅退出）
  hub.py            # ControlHub：FIFO + 唯一 worker + 状态快照 + 设备版本 + 状态机
  device_manager.py # DeviceManager（真实 AD9910 / Fake）与参数校验
  state.py          # applied state 快照（线程安全深拷贝）
  commands.py       # 命令模型
  config_store.py   # JSON 配置管理（schema/路径安全/原子写）
  import_ini.py     # 旧 ini -> JSON 一次性导入
  rpyc_service.py   # RPyC 服务（兼容旧方法 + 新方法 + 连接日志）
  web.py            # Tornado HTTP API + WebSocket + 静态文件
  static/           # 前端（index.html / style.css / app.js）
  tests/            # pytest 测试套件
  docs/             # 问题复盘与设计决策（见 docs/README.md）
```

### 本次并发编辑回归

- `node control_service/tests/test_bump_at_caret.js`：光标按位调节。
- `node control_service/tests/test_editor.js`：设备级串行、草稿、冲突、重试、断线与状态合并。
- `control_service/tests/test_browser_editing.py`：Playwright Chromium + fake DDS，验证
  跨设备连续更新时输入/焦点/选区保留、同设备冲突、重试、设备切换和重连。
  未安装 Playwright 时该模块跳过；需要本地可用的 Chromium 浏览器。

以上为离线软件验证，不能代替现场硬件验收。

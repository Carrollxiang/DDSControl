# AD9910 启动流程：开源驱动对照与现场验证

调研日期：2026-12-22。已阅读本仓库启动/幅度排障记录、时钟记录和实际驱动代码；未连接硬件。本次只增加调研记录，不修改控制逻辑。

## 参考实现与适用范围

- [M-Labs ARTIQ AD9910 驱动](https://github.com/m-labs/artiq/blob/master/artiq/coredevice/ad9910.py)：重点参考 `init`、`set_cfr1`、`set_cfr2`、`set_mu`。这是实验控制系统中的完整实现，但 Urukul 的 CPLD、SPI 和复位条件不同于本项目 FX2 USB 评估板。
- [Linux v3.10 AD9910 C 驱动](https://github.com/torvalds/linux/blob/v3.10/drivers/staging/iio/frequency/ad9910.c)：ADI 作者的历史 staging 驱动。初始化明确写 CFR1/2/3，参数接口包含 AUX_DAC、FTW/POW/ASF、同步、DRG 和八个 profile。它同时开启多种功能，缺乏完整回读验收，不能因为出现在 Linux 中就直接照抄其寄存器值。
- [ADI AD9910 Rev. E 数据手册](https://www.analog.com/media/en/technical-documentation/data-sheets/ad9910.pdf)：寄存器表、Figure 30 时钟路径、I/O_UPDATE 时序为最终依据。

ARTIQ 的初始化先写 CFR1 并更新，通过读取 AUX_DAC 低字节是否为复位值 0x7F 检查通信，再设置 CFR2、配置 CFR3 的 PFD reset；启用 PLL 时释放 PFD reset 并检查锁定，最多等待约 100 ms。随后按配置处理同步。它并非在 init 中初始化八个 profile，输出参数由后续设置方法写入。

## 单音 profile 模式需要哪些寄存器

以下是针对本项目的初始化建议，不是所有驱动必须按同一顺序写所有地址。

| 地址 | 寄存器/长度 | 本项目启动动作 |
|---|---|---|
| 0x00 | CFR1，32 bit | 显式关闭 RAM、OSK 和不需要的 power-down/clear 功能，选择 sine/cosine，配置与板级接线一致的串行模式；写后更新 |
| 0x01 | CFR2，32 bit | 开启 bit24 profile ASF；关闭 DRG、并行数据口和内部自动 IO_UPDATE；按需保留 bit22 SYNC_CLK 输出供测量；写后更新 |
| 0x02 | CFR3，32 bit | 显式设置 bit15 分频旁路、bit14 ResetB、bit8 PLL enable，以及使用 PLL 时的 N/VCO/ICP；写后更新 |
| 0x03 | AUX_DAC，32 bit | 复位后真实读取低字节 0x7F 检查通信（不是芯片 ID）；如要控制 DAC 满量程电流，再按 RSET/目标电流写入 |
| 0x0E–0x15 | Profile 0–7，各 64 bit | 写目标 FTW/POW/ASF；确定性启动建议初始化全部八组，避免切到残留 profile；真实回读核对 |
| 0x07/08/09 | 独立 FTW/POW/ASF，32/16/32 bit | 普通单音 profile 启动不必重复写；OSK/RAM/并行模式需按实际数据路径配置，不能替代 profile 的 ASF |
| 0x04 | IO_UPDATE rate，32 bit | 内部自动更新关闭时无需主动配置；此寄存器不是软件触发 IO_UPDATE 的命令 |
| 0x0A | Multichip sync，32 bit | 单板可依赖明确复位状态；多板相位同步才需要额外配置和校准 |
| 0x0B–0x0D | DRG limit/step/rate，64/64/32 bit | DRG 禁用时无需逐个写零；启用扫频时另行配置 |
| 0x16 | RAM 数据端口 | 单音启动不需要写 |

回读首先确认串行线路方向及 SDIO/SDO 配置。寄存器 buffer 回读正确不等于已通过 IO_UPDATE 进入活动状态，仍应结合实际输出验收。PLL_LOCK 是引脚/板级状态，不是一个通用 SPI 状态寄存器。

## 推荐的确定性启动流程

1. 枚举并独占 USB；无设备和驱动错误都不能标记 ready。确认 FX2 固件与 GPIO 配置；固件是否要重下载应依据实际枚举/固件状态，不依据 `.npy`。
2. 确认供电和外部参考时钟稳定，将输出置于受控状态。按板卡接线产生 MASTER_RESET 脉冲并等待规定时间。芯片复位、FX2 固件下载、DLL Reset 是不同层次的操作。
3. 配置 CFR1 串行模式，产生明确 IO_UPDATE 上升沿。真实读取 AUX_DAC；失败则停止启动。默认值检查只适用于已知复位后的设备。
4. 写确定的 CFR2/CFR3，并分别更新。PLL 模式处理 PFD reset/释放、等待锁定并超时报错；PLL bypass 模式验证时钟，不应等待 PLL_LOCK。
5. 根据最终 SYSCLK 重新编码全部目标 profile，写入后统一更新。profile 引脚在更新期间保持稳定，最后选择目标 active profile。
6. 回读 CFR1/2/3、AUX_DAC 和 profile，记录期望值/实读值/板号；测量输出或 SYNC_CLK，通过后再标记 ready。读回能力未恢复前，明确显示 host_applied 状态。

IO_UPDATE 应只改变对应 GPIO 位并保留其它位。电平宽度须满足数据手册与实际 SYNC_CLK，不能用 USB 函数调用次数证明时序可靠。USB 较慢通常提供足够宽度，但依然需要确认芯片引脚上的实际脉冲。

## 当前代码中已确认的缺口

- `AD9910.__init__` 用 `.npy` 是否存在决定是否下载固件和 reset；磁盘文件不能证明硬件处于相同状态。
- 服务启动的 `apply_clock` 只写 CFR3；不能清除残留 RAM/OSK/DRG/并行端口状态。启动配置的按位修改又以镜像为基础，会保留其它未知位。
- `spi_read` 实际读取 `.npy`，硬件读代码被注释。页面与写后镜像都无法证明 SPI 传输或更新成功。
- `reset` 虽在镜像中放入全部默认寄存器，但实际仅写 CFR1/2/3；不能把镜像中的 profile 初值视为实际已下发。
- `update` 固定写 Port E 为 0x80、0x90、0x80，直接清除 profile 选择位。会把 active profile 改为 0，也可能影响其它端口功能。
- profile setter 和 `set_register_bit` 使用 XOR 翻转 IO_UPDATE，而非统一的保留其它位的低→高→低操作。它不一定导致漏更新，但行为依赖进入时电平，应该统一。
- 旧 `set_config` 的 sine 选项写到 CFR2 bit16，而正确目标是 CFR1 bit16；该问题限于调用这个旧入口时，不能直接归因到当前服务。

## 偶发半频的现场区分方法

首先记录异常当时的板号、目标 profile、实际 profile 引脚、期望/实读 CFR3、期望/实读 profile FTW、外部 REF_CLK 和 SYNC_CLK。不要先复位消除证据。

低于 Nyquist 且测量的是基波时：

`f_out = FTW × f_SYSCLK / 2^32`，因此 `f_SYSCLK = f_out × 2^32 / FTW`。

同时测量 `SYNC_CLK = SYSCLK / 4`（须开启输出），可以独立于 profile 编码判断实际内核时钟。

| 现场结果 | 优先调查 |
|---|---|
| SYNC_CLK 也减半，FTW 正确 | 实际参考源/分频/PLL 配置、CFR3 是否更新、时钟输入信号质量 |
| SYNC_CLK 正常，FTW 减半 | 软件按错误 SYSCLK 编码，旧 profile 未重编，或选错 profile |
| 实读与镜像不一致 | SPI 模式、GPIO/固件、写入路径，以及其它程序占用/改写 |
| 回读正确，输出仍是其它 profile | profile 引脚、IO_UPDATE、活动状态与 buffer 的区别 |

当前仓库记录的现场基准为 REF_CLK=1000 MHz、÷2 使能、PLL bypass、SYSCLK=500 MHz；这个配置下 110 MHz 的 FTW 应为 0x3851EB85（四舍五入）。把 SYSCLK 错当成 1000 MHz 会生成 0x1C28F5C3，实际输出约 55 MHz。

数据手册允许最高 1 GSPS 内核运行；“本批板旁路后停振”是现场观察，不能推广成 AD9910 禁止 1 GHz 直入。旁路后的无输出还需检查时钟幅度/接线、更新和真实寄存器。上述现场时钟值也应以引脚测量复核。

原排障文档把“官方软件每次都会重新下载固件并完整配置全部 profile”作为既定事实，但当前没有官方源码、USB 抓包或寄存器记录支撑这一完整表述。官方软件可作为对照实验，具体初始化动作仍待验证。

## 实施优先级

先恢复一个独立的真实硬件回读接口，保留镜像接口供兼容；随后统一保留 GPIO 状态的 IO_UPDATE、建立显式完整初始化和失败状态、最终用冷启动/服务重启/官方软件切换后三种场景验收。所有步骤均需逐板验证。不要仅凭新增延时或反复重写 CFR3 判定问题已解决。

## 补充：ADI 原装评估板 USB 路径（用户确认板型后）

上述优先级中的“恢复回读”应理解为单独验证底层读通路，不能直接启用当前注释代码取代镜像。用户反馈历史上回读不可靠；目前没有证据证明原作者采用镜像是不必要的，也没有证据证明芯片/评估板全部寄存器都无法可靠回读。

本次检索没有找到可确认成熟、直接适配 ADI 原装评估板自带 USB、能原位替换本项目的开源库。已筛选：

| 候选 | 实际适配 | 结论 |
|---|---|---|
| ARTIQ | Urukul/CPLD | 寄存器与时序参考，不能替换 FX2 USB 层 |
| [snu-quiqcl/AD9910](https://github.com/snu-quiqcl/AD9910/blob/main/python/AD9910.py) | Python 类依赖 ArtyS7 FPGA | 虽称 evaluation board，仍不是板载 USB 的替代库 |
| [JQIamo/ad9910-dds](https://github.com/JQIamo/ad9910-dds) | 自制 DDS 硬件 | 不适配原装板 USB |
| [jasongzy/AD9910](https://github.com/jasongzy/AD9910) | STM32F103 第三方驱动板 | 不适配原装板 USB |
| [krbjila/labrad_tools](https://github.com/krbjila/labrad_tools/tree/master/ad9910) | Arduino 控制层 | 不适配原装板 USB |

最贴近当前链路的资料：

- [ADI：64 bit adiclockeval.dll for AD9910 evaluation board](https://ez.analog.com/data_converters/dds/f/q-a/28365/64-bit-adiclockeval-dll-for-ad9910-evaluation-board)：ADI 说明随评估软件提供的 DLL 不作为开发 SDK 提供文档，建议采用有文档的 CyUSB.dll。注意 CyUSB 只解决 USB 传输 API，并不自动提供 AD9910 固件命令协议，不能只换 DLL 名称。
- [ADI：AD9910 Cypress USB Driver](https://ez.analog.com/data_converters/dds/f/q-a/28572/ad9910-cypress-usb-driver)：直接讨论 adi_cyusb.sys、ADI_CYUSB_USB4.dll 和 CyUSB.dll，存在驱动绑定与环境差异。
- [ADI 官方评估板页面](https://www.analog.com/en/resources/evaluation-hardware-and-software/evaluation-boards-kits/EVAL-AD9910.html)：列有 2.1.0 安装包和 USB EEPROM 升级工具，说明新版 USB 驱动支持 32/64 位，老板需要升级 EEPROM。不能据此推断旧 adiclockeval.dll 可供 64 位 Python 加载；本次未安装驱动或刷写固件。
- [ADI：AD9957 eval board, from Linux](https://ez.analog.com/data_converters/dds/f/q-a/29977/ad9957-eval-board-from-linux)：员工历史回复称提供 AD9957/AD9910 GUI 源码，附件名 AD9957Code1.0.0.zip。本次找到历史说明，但未成功获取并检查附件，不能把它当作已验证可用的 AD9910 SDK。
- [沈杨超博士论文附录 B](https://info.phys.tsinghua.edu.cn/kimkihwan/assets/pdf/theses/2018_07_Yangchao_Shen.pdf)：搜索索引展示 Mathematica 调用 adiclockeval.dll 的控制代码及 DDSGetRegValue 等函数声明。与本项目链路更接近，但全文下载未成功，未验证实际回读实现或可靠性。

明确的回读注意事项见 [ADI：AD9910 SPI Read](https://ez.analog.com/data_converters/dds/f/q-a/29672/ad9910-spi-read/250378)：读 profile 0x0E–0x15 时，外部 PROFILE 引脚必须选中对应 profile；写入没有这个要求。ADI 还建议降低 SCLK 并确认 IO_RESET 不悬空。该帖子使用外部微控制器，不能直接证明 FX2/DLL 也有同一故障。

当前项目的 profile getter 已经尝试设置 profile 引脚，因此不能把以上注意事项直接认定为本项目根因。接下来应先验证 CFR1/2/3 等非 profile 地址，再分开验证 profile 读取，比较三线/四线模式、返回长度、字节/位编码与 GPIO 方向。只读失败应形成独立诊断结果，暂时保留镜像供正常控制使用。

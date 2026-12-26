# control_service 文档

本目录记录控制服务的问题复盘、设计决策与运维约定。代码与注释仍是第一手依据，
文档用于解释「为什么这样写」，避免同一坑重复踩。

| 文档 | 内容 |
|---|---|
| [atompilot-simulator-integration.md](atompilot-simulator-integration.md) | WindFreak / DDS 模拟服务启动、AtomPilot 地址与调用示例、HTTP 故障配置及验收 |
| [ad9910-official-source-findings.md](ad9910-official-source-findings.md) | 官方 VB6 源码中的 GPIF 回读、GPIO 映射、启动与更新时序，以及旧版代码迁移限制 |
| [ad9910-startup-library-comparison.md](ad9910-startup-library-comparison.md) | 开源驱动对照、寄存器清单与半频诊断方法 |
| [ad9910-clock-refclk-sysclk.md](ad9910-clock-refclk-sysclk.md) | AD9910 输出频率减半 / 停振 / 单板无输出复盘：REF_CLK 与 SYSCLK 分离、CFR3 ÷2 分频器、IO_UPDATE 上升沿、逐板重写时钟、修改方案与自检清单 |
| [ad9910-startup-and-amplitude-troubleshooting.md](ad9910-startup-and-amplitude-troubleshooting.md) | 启动链路梳理、Python 连不上/改参无效而官方软件正常的根因、`.npy` 跳过固件/reset、ASF 开关、amp=1.0 回绕与 `sqrt(0.2)` 上限、ART 单位/端口/返回值变化汇总及离线验证 |

## 结论速查

- **时钟只声明两件事**：`--refclk`（外部参考，官方软件 External Clock）与
  `--divider-disable`（是否勾选 Divider Disable）。`SYSCLK` 由公式推导，禁止手工填写。
- 本实验室：`REF_CLK = 1000 MHz` + ÷2 使能 → `SYSCLK = 500 MHz`；
  `FTW = round(freq / SYSCLK × 2^32)`。
- `CFR3 = 0x1F3F4000`（÷2 使能）是正确值；`0x1F3FC000`（旁路 ÷2、1 GHz 直入）
  在本批评估板上会**停止输出**。
- `reset()` 必须给 IO_UPDATE 完整的 `0→1→0` 脉冲，否则 CFR1/2/3 是否生效取决于
  端口上电电平，时钟配置会不可复现。
- **启动不再依据 `.npy` 是否存在跳过初始化**：枚举时下载现有固件、配置 GPIO、
  复位芯片、写 CFR1/2/3 与 AUX_DAC，并恢复八个单音 profile。镜像只恢复单音选项和
  profile 原始字，随后应用启动配置。重启会短暂中断输出，尚需上机验收。
- **正常状态仍来自 `.npy`**；独立 `diagnose_register` 接口用于实验性硬件回读，
  不替换镜像或递增设备版本。读取 profile 会短暂切换实际输出。
  当前行为与接口见 [服务 README](../README.md#生命周期与安全行为)；
  [启动与幅度问题汇总](ad9910-startup-and-amplitude-troubleshooting.md) 保留改造前记录。
- **amp 已允许到 1.0**：`encode_amplitude(1.0)` 必须饱和到 `0x3FFF`（不能按位截断
  成 0）；RPyC `adjust_amplitude` 上限为 `1.0`，不再使用 `sqrt(0.2)=0.4472`。
  若 amp 仍没反应，先检查 CFR2 的 `enable_profile_asf` 是否为 true。

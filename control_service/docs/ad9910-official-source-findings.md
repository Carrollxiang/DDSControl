# AD9957Code1.0.0 解压源码中可利用的 AD9910 实现

检查日期：2026-12-22。用户确认使用 ADI 原装 AD9910 评估板，约 2019 年购买。购买年份不能确定芯片修订版、板卡 revision 或 USB EEPROM/运行固件版本。以下来自本地源码静态检查，未执行 VB6 工程、未连接硬件。

## 1. 压缩包确实包含 AD9910 工程

`AD9957Code1.0.0/AD9910Ev.vbp` 指定标题 AD9910 Evaluation Software，输出 AD9910Ev.exe，主类为 `cAD9910EvalBd`。它是 VB6 工程，不是现代 SDK。包内 `startup.log` 时间为 2008-01-15，且该次日志没有连接开发板；不能把它视为硬件验证记录。

最有价值的文件：

| 文件与位置 | 内容 |
|---|---|
| `cAD9910Evbd.cls:3749` | 实际使用的寄存器硬件回读 `USBSerialReadPKT` |
| `cAD9910Evbd.cls:3904` | GPIF 读取、读标志清除与 16 bit 数据拆解 |
| `cAD9910Evbd.cls:813` | 读取开始前的 CSB/SCLK 设置 |
| `cAD9910Evbd.cls:856` | SPI 每一位如何包装成 GPIF 数据 |
| `cAD9910Evbd.cls:1788` | MASTER_RESET 与 IO_UPDATE 的保留其它 GPIO 位的脉冲 |
| `cAD9910Evbd.cls:54` | 评估板 GPIO 信号映射 |
| `mMain.bas:229` | 程序启动时的 GPIO、复位、器件检测顺序 |
| `clsEZUSB.cls:304` | 旧 Windows 驱动的 Bulk transfer 封装 |
| `frmControl.frm:2435` | SR3 的 SYSCLK 计算方法 |

注意：`USBCom.bas` 不在 `.vbp` 的 Module 列表中，不能把它当作该工程的实际调用路径；主类里注释掉的早期 USBSerialRead 实现也不是当前入口。

## 2. 官方源码明确实现了硬件回读

主调用链：

```text
USBSerialReadPKT
  → 对 profile 地址保存/切换 SelectedProfile，等待 0.55 秒
  → USBInitiateSerialRead
      SetAutoCSBMode(0)
      确保 SCLK 为低（以实际代码为准，旁边注释有误）
      CSB 拉低
  → USBWriteSerialPkt16：发送读指令
  → USBReadSerialPKT16：获取 GPIF 采样
  → 从 SDIO 或 SDO 对应位逐位重建寄存器值
  → USBTerminateSerialRead：恢复 auto CSB，CSB 拉高
  → 恢复 SelectedProfile
```

其中 `Delay 0.55` 调用 `Utility.bas:685` 的 Timer 秒计时，确实是约 550 ms；这说明该版本有显式等待，不说明所有 AD9910 都要求这么长的等待。profile 回读会暂时切换输出组，因此也不是无扰动的状态查询。

`USBReadSerialPKT16` 的细节尤其值得参考：

1. 每个串行位对应一个 16 bit GPIF 采样；32 bit 寄存器取得 64 USB 字节，64 bit profile 取得 128 USB 字节。
2. 先设置采样计数，再 `SetRdBackMode(True)` 触发 GPIF，紧接着 `SetRdBackMode(False)` 清除标志，然后取回数据。
3. 源码明确解释必须清除标志，否则下次设置读计数时固件会再次填充 EP8 buffer。
4. 只取每两个字节中的低字节，再取 SDIO bit0 或 SDO bit1。此处拿到的是串行位采样，不是直接打包好的寄存器字节。
5. USB full/high speed 分别使用 32/256 个采样的分包大小，对应 64/512 USB 字节。

当前项目的 `ad9910.py` 却采用 DLL 的 nibble 编码/解码，底层调用 `adiclockeval.dll::SpiRead`。DLL 可能已经处理 GPIF 包装；目前没有其实现，不能把上述字节长度直接塞给现有 SpiRead，也不能据此认定当前解码必然错误。应对照 DLL 实际返回字节或 USB 抓包确认。

这支持“当年读通路确实需要特别处理”的判断，但不能确定师兄遇到的具体故障，也不能推出“评估板天生无法回读”。

## 3. GPIO 映射可直接指导现有代码审查

| 物理 FX2 端口 | bit | 信号 |
|---|---|---|
| A | 1 | CSB |
| A | 2 | IO_RESET |
| A | 3 | MASTER_RESET（源码名 RESET57） |
| A | 4 | EXT_PWR_DWN |
| B | 0 / 1 | SDIO / SDO |
| D | 5 / 6 | SYNC_SMP_ERR / PLL_LOCK |
| E | 0–2 | PROFILE0–2 |
| E | 3 | OSK |
| E | 4 | IO_UPDATE（源码名 REGUD） |
| E | 7 | REGUD_EN |
| CTL | 0 / 1 | SCLK / WCLK |

**枚举编号不同**：VB 的 `fx2_PortD=0, PortA=1, CTL=2, PortB=3, PortC=4, PortE=5`；当前 DLL wrapper 的端口参数则是 A=0、B=1、C=2、D=3、E=4。迁移应按物理端口名，不能复制 VB 枚举数字。

官方 `StrobeREGUD` 只切换 Port E bit4，保留 profile、OSK、REGUD_EN 等其它位。这直接支持修正当前 `update()` 固定输出 0x80/0x90/0x80 的建议。后者会强制 profile0，还会改变其它控制位。

启用 PLL 时，按该板接线可通过当前 wrapper 的 `get_port_value(3)` bit6 读取 PLL_LOCK，无需先解决 SPI 回读；仍需核对实际板卡 revision/原理图。PLL 旁路模式不应以 PLL_LOCK 作为启动成功条件。

## 4. 启动行为：需要纠正此前的推断

`mMain.bas` 的实际顺序是：获取端口值作为软件 buffer → CSB 高 → REGUD_EN 高 → MASTER_RESET → DetectDUT 硬件回读 → 再次 MASTER_RESET → 加载界面。

这段流程没有展示“每次启动必下载 FX2 固件、再将所有 profiles 全部重写”。不能再把此前排障文档的该表述当作已证实事实。官方同样维护软件寄存器镜像，并在复位时更新镜像；镜像本身不是错误，关键是与硬件复位、写入、回读的关系。

## 5. 不应直接照搬的旧版内容

- `DetectDUT` 比较 AUX_DAC 的完整值 0x00007F7F，并读取地址 0x1F 的 40 bit ID；不能照搬成现代器件的启动验收条件。
- `InitRegMap` 含 0x05/0x06 的 48 bit 定义，ID 定义也和现代公开寄存器表不同；可能是早期 silicon 支持，具体修订版尚未确认。
- 此工程使用旧 EZUSB 的 DeviceIoControl/pipe 路径，不直接调用当前的 adiclockeval.dll，不能视为当前 DLL 源码或可原位替换的库。
- `USBSerialReadPKT` 出错时可能在恢复 profile 前退出，源码有变量拼写/注释遗留问题；移植应补充统一清理和错误检查。
- 本目录未见 FX2 固件源码、HEX 或 DLL 实现；它主要补全主机端协议与时序。

## 6. 对本项目可执行的改进方向

1. 可以先依据 GPIO 映射统一 IO_UPDATE 操作，只改 bit4、保持其它位，不依赖 SPI 回读。
2. 完整初始化与镜像存在性解耦，明确复位、GPIO、CFR 与 profile 下发的职责。
3. 保留 `.npy` 兼容路径，另做独立诊断读取：先读 CFR1/2/3 等普通寄存器，记录原始返回值与解码结果，再验证 profile。所有临时 GPIO/CSB 状态均应在失败时恢复。
4. 只有确认现有 DLL 的 SpiRead 返回格式或取得抓包证据后，才决定修正解码，或根据这里的 GPIF 协议另写 USB 后端。
5. 按实际板卡 revision、芯片顶标、USB VID/PID、驱动/DLL/固件版本建立记录；约 2019 年购买不能替代这些信息。

此次仅整理源码证据，未修改控制代码，也未将任何旧固件写入开发板。

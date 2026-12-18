# Z5 II QEMU 模拟器研究

本目录是在 Z8 QEMU 机身实现上推进 Nikon Z5 II C1.20 离线模拟的研究区。当前已解析官方固件和 GPL 源码，加入独立的 `nikon-z5ii-lab` 机身，让原厂 EG 主固件与真实 EX MCU 固件联合运行，并定位到扫描输出、外部按键矩阵和主控界面启动之间的下一处卡点。

## 2026-12-18 单卡与拍摄信息界面

隔离版 v21 两次冷启动均完成 exFAT 读写，原厂固件显示拍摄参数和约 3.8k 张剩余容量。卡 2 错误已消失。取景区仍是黑底，按键报告有变化，菜单尚未打开。

详见[实验过程和复测方法](docs/progress-20261218.md)、[验证摘要](docs/status-20261218.json)及[补丁适用条件](patches/README.md)。v21 增量依赖独立的 v14 模拟器基线，下面的 036 配置仅供回溯。

## 2026-12-16 及以前的结果

- 官方 Z5 II C1.20 固件 `Z5_2_0120.bin` 的 SHA-256 为 `96fa8c2d735864c4c612dee498818f2e3b6911458b13ad55befcfe9ffdf35af9`。5 个组件和整包 CRC16 均通过。
- 官方 GPL 源码已核对。设备树中的 `memory@A07800000`、串口和 `rdinit=/sbin/init keepinitrd` 等信息与固件内 DTB 一致。LI 内 Linux 尚未实际启动。
- 最新 QEMU 二进制为 `work/qemu-system-aarch64.z5ii-036-matrix`，SHA-256 为 `5939467f1e160e7172103687ce6fbbebadae1a29c3d19fe98db3a2cb451a4864`。对应补丁可以干净应用到本地 Z8 QEMU 基线。
- `state-z5ii-036` 运行 90 秒后没有未知访问、模型拒绝或采集错误。主控与外部 MCU 交换了 123 个主控帧和 13,442 个 MCU 帧，`bad_frames=0`。
- `engine1548` 扫描输出已经活动，状态为 `active=true, ticks=86, acks=87`，但 `frames=0, width=0, height=0`。定时 VSync 已运行，显示层描述符仍未填写。
- 已确认 Z5 II EX 固件不使用 Z8 模型里的 `0x22/0x23` I2C 按键扩展芯片。它使用自己的 GPIO 矩阵：`F7–F12` 是输入行，`F2–F6` 是扫描列，30 个交叉点中有 21 个会产生真实 switch report。
- QEMU 已加入 `mcu-pin-shorts` 属性来闭合一行动一列的开关。`F10-F2` 会产生报告偏移 `0x43`，与 Z8 已验证的 MENU 槽位一致，但这一点在 Z5 II 上仍只是待验证假设。一次启动中扫描全部 21 个有效交叉点，没有任何按键使图形包或扫描帧增加。
- 在扫描输出活动后按 `F10-F2`，真实 MCU 会发出报告，主控把 52 字节按键状态中的对应字从 `0` 改为 `0x8000`，随后更新派生状态和已注册回调对象。事件队列 `0xa033854f8` 实际保存对象 `0xa0282e200`，事件已通过 `0x40d626d4 -> 0x40d56110 -> 0x40d5297c` 成功入队。
- 在受控配置中启用现有 `eye-peer-model` 和 `imu-model` 后，I2C 通道 3 的 `0x38` 与 `0x68` 等待消失，IMU 记录到 4,620 次读取。固件随后开始探测新的 I2C 通道 3 地址 `0x48`，说明外设初始化前进了，但显示源与图层描述符仍为全零。
- 正确反汇编后，显示层写入函数为 `0x402b5638`，上层合成入口为 `0x402cbbd8` 和 `0x402d7490`。在 65 秒基线和按键测试中，这些入口及调用点命中次数均为 0，说明界面任务尚未进入合成路径，而不是图层参数被拒绝。
- 服务信号量只观察到启动时的一次写入，CPU3 轮询期间没有新的写入。提前授予会让未布置的服务代码跳到 0，因此模型仍保持未授予状态。图形包仍保持 2,465，扫描帧仍为 0。
- 用裸 Z8 C3.11 MAIN 做最新回归时，全部 47 行 `Z8_*` 日志与改动前一致，首个未知访问仍为 `0x41185c00` 读取 `0x14154040`。

完整证据、失败尝试和下一步见 [推进记录（2026-12-16）](docs/progress-20261216.md) 与 [首轮记录](docs/progress-20261215.md)。所有结论仅限离线模拟。此目录没有修改 Z5 II 固件，也没有进行真机测试。

## 文件

- `tools/z5ii_container.py`：RSA 槽解封、AES-CTR 解密、目录解析、组件和整包 CRC 校验。
- `tools/run_z5ii_boot.py`：可复现的 WSL/QEMU 启动试验脚本。
- `tools/wsl_probe_state.py`：启动 Z5 II、暂停 QEMU 并采集 CPU、QOM 和内存状态。
- `tools/wsl_probe_contacts.py`：探测已假设的 I2C 按键扩展芯片输入。Z5 II 当前路径不读取这两颗芯片。
- `tools/wsl_probe_gpio_inputs.py`：逐脚改变 EX MCU 输入电平，找出哪些引脚会进入 switch report。
- `tools/wsl_probe_matrix.py`：闭合单一行列开关，采集完整 6×5 按键映射或注入指定按键。
- `tools/wsl_probe_action.py`：等待扫描输出活动，可再等待指定数量的 VSync 周期，然后注入一次矩阵键或原始引脚，并通过 CPU0 页表读取主控按键状态、派生状态、回调对象及后续图形与 CPU 状态。
- `tools/wsl_probe_keyscan.py`：一次启动依次闭合多个矩阵交叉点，记录图形与扫描输出是否发生变化。
- `tools/qemu_trace_z5ii.c`：只读 QEMU TCG 插件，记录指定函数 PC、寄存器、事件入队和 I2C 请求参数。
- `profiles/z5ii-eg-mcu-001.json`：主配置，包含真实 EX MCU、扫描输出、图形和 1782 控制模型。
- `profiles/z5ii-eg-mcu-002-sensors.json`：在主配置上仅增加眼传感器和 IMU 模型的受控配置，用于检查这两个 I2C 对端对启动的影响。
- `profiles/z5ii-eg-menu-trace.json`：在当前基线配置上打开只读服务信号量访问日志。
- `profiles/z5ii-eg-boot-g1.json`：从开机起保持 `G1` 为低电平，用于检查启动半按类输入是否影响界面初始化。
- `patches/0001-add-nikon-z5ii-lab.patch`：相对于本地 Z8 QEMU 基线的 `lab.c`、STM32 头文件和 MCU 桥接头文件增量。
- `reference/z8-qemu/`：Z5 II 修改后的源码副本、对应基线和补丁来源。
- `docs/progress-20261215.md`：首轮哈希、失败路径、按键矩阵和对寄存器模型的证据。
- `docs/progress-20261216.md`：事件队列更正、眼传感器与 IMU 实验、I2C `0x48` 定位和显示合成入口检查。

`work/`、`reference/gpl/`、原始固件、密钥、解密组件、QEMU 二进制、运行日志和虚拟介质都不提交到 GitHub。

## 复现

固件解析需要用户本地的原厂整包和 RSA 密钥：

```powershell
python .\Z5II-emulator\tools\z5ii_container.py `
  --firmware .\Z5_2_0120.bin `
  --pem <path-to-Z5II-Firmware-RSA-2048.pem> `
  --out .\Z5II-emulator\work\z5ii-c120-decrypted
```

在 Ubuntu 24.04 中运行当前 90 秒基线并采集状态：

```powershell
wsl.exe -d Ubuntu-24.04 --exec python3 '/mnt/d/AI/codex工作文件夹/z8/Z5II-emulator/tools/wsl_probe_state.py' `
  --profile profiles/z5ii-eg-mcu-001.json `
  --tag z5ii-next `
  --seconds 90
```

重新采集 6×5 矩阵：

```powershell
wsl.exe -d Ubuntu-24.04 --exec python3 '/mnt/d/AI/codex工作文件夹/z8/Z5II-emulator/tools/wsl_probe_matrix.py' `
  --profile profiles/z5ii-eg-mcu-001.json `
  --tag matrix-next `
  --boot-seconds 50
```

在扫描输出活动后注入一次 MENU 并观察 20 秒：

```powershell
wsl.exe -d Ubuntu-24.04 --exec python3 '/mnt/d/AI/codex工作文件夹/z8/Z5II-emulator/tools/wsl_probe_action.py' `
  --profile profiles/z5ii-eg-mcu-001.json `
  --tag menu-next `
  --matrix-pair F10-F2 `
  --press-seconds 2 `
  --settle-seconds 20
```

## 边界

这是研究用离线模拟环境。离线测试不能证明实机显示、菜单、镜头、对焦、图像质量、温度或功耗。下一步仍需追踪主控的 switch report 分发，验证菜单操作与传感器取景。

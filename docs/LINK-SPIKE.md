# LINK-SPIKE：`chaos_link.ko` 最小恢复模块可行性

> 状态：**静态调研完成；ABI host 测试通过；模块未交叉编译、未真机验证**。
> 本文只回答“能不能做、缺什么、怎么退”，不把骨架当成品。
> 范围对应 [27-落地实施计划](27-落地实施计划.md) §4（WP1 / L-01、L-02）与
> [28-多设备与固件升级策略](28-多设备与固件升级策略.md) §3（启动 guard）。
> 本轮未修改 `supervisor/src/`、`installer/`、`tools/build_ko.sh`。

## 0. 结论

| 能力 | 结论 | 依据 | 验证级别 |
|---|---|---|---|
| 独立 `.ko`、自己注册 `/dev/chaos_link` | **可行** | 原生插件与 fetch 模块已用同一套 ctor → `register_driver` 路径；本 spike 已按该形状写出骨架 | 静态 + host ABI |
| 与 `chaos_sup` 同时驻留、link 先加载 | **有证据可行** | 真机曾同时加载灵动点 + Super Launcher + 毛玻璃三个原生模块；插件逐个 insmod、互不拖垮 | 文档/真机记录 |
| link 独立占 BT/SPP、sup 崩后 App 仍能 HELLO | **未确认** | 现有 bridge 的 SPP 载波依赖 7 个**未进已审计符号表**的原始地址；且要求独立任务组 | 未验证 |
| 恢复包 / A/B / 改启动选择 / 重启 | **未实现** | 本 spike 只留状态字段与 `-ENOSYS` 命令桩 | 未实现 |

**一句话**：最小模块“加载 + 建节点 + 读状态”这条路成立，可以继续做；
“独立占 BT + sup 崩后仍可连”是整条恢复闭环的真正门槛，目前**没有证据**，
必须先补齐 BT/SPP 符号与单 owner 规则，再谈 L-03 之后的事。

## 1. 现有模块怎么注册 `/dev`、怎么构建、怎么加载

### 1.1 注册节点：ctor + `register_driver`

原生模块的标准形状在 `plugins/native_sdk/module.inc`：

- fops 是 0x40 字节的固定结构（open/close/read/write/seek/ioctl/poll），
  见 `module.inc:72-81`。
- 构造函数放进 `.init_array`，insmod 时执行，见 `module.inc:247-248`。
- ctor 内调用 `register_driver(path, &fops, 0666, 0)`，返回 0 才算节点建成，
  见 `module.inc:271-279`。
- 卸载钩子通过 `module_initialize(struct mod_info *)` 交给 modlib，
  见 `module.inc:291-303`。

`chaos_sup` 是同一套内核约定的 Rust 版本：`chaos_ctor` 写 fops 四件套并调用
`register_driver("/dev/chaos", ..., 0x1B6, 0)`（`supervisor/src/lib.rs:136-155`），
`module_main` 只是再调一次 ctor（`lib.rs:201-205`），`chaos_dtor` 反注册
（`lib.rs:191-198`）。注意 `0x1B6` 与 `0666` 是同一个值。

结论：**设备节点不是内核自动发现的，完全是模块自己在 ctor 里注册的**。
因此“link 自己建 `/dev/chaos_link`”与 sup 的 `/dev/chaos` 不冲突，前提是路径唯一。

### 1.2 构建：C 模块走 clang + `ld.lld -r` + `merge_sections.ld`

现有两条可复用路径：

- `tools/build_plugin.py:34-53`：043 实机验证过的 CFLAGS（`--target=arm-none-eabi`、
  `-mcpu=cortex-m33`、`-mfloat-abi=soft`、`-Oz`、`-ffreestanding`、`-fno-builtin`、
  `-fno-unwind-tables`、`-fno-jump-tables` 等）。
- `tools/build_plugin.py:238-244`：`ld.lld -r -T tools/merge_sections.ld` 部分链接；
  链接脚本把 `.text.*` 合并成 `.text` 并 `KEEP(.init_array)`，同时丢弃
  `.ARM.exidx/.ARM.extab`（`tools/merge_sections.ld:49-71`）。
- `chaos-fetch/build.py:392-404`：独立的 C 模块示例，`ld.lld -r -T tun_module.ld`
  产出 ET_REL，文件名可以叫 `.bin`，本体仍是 ELF。
- 校验用 `tools/verify_chaos_ko.py`：ET_REL / EM_ARM / 零未定义符号 / `.text` 非空 /
  `.init_array` 存在 / 重定位类型白名单（`verify_chaos_ko.py:13-16,50-66`）。

Rust 主模块则由 `tools/build_ko.sh` 负责：先编 Rust 静态库，再把
`supervisor/bridge/*.c` 四个文件单独编译并和 Rust `.a`、network `.o` 一起
用 `rust-lld -r --gc-sections ... -T merge_sections.ld` 链成 `chaos_sup.ko`
（`tools/build_ko.sh:117-145`）。**这条流程不能直接拿来编 link**，因为它默认
模块目录是 `supervisor/` 且把 bridge/network 全部塞进去；link 需要独立入口，
本轮因此新增 `supervisor/link/build.sh`，没有改 `build_ko.sh`。

### 1.3 加载：安装器写 `/data/rc.d/chaos.sh`，脚本 `insmod`

安装器只把脚本写到 `/data/rc.d/chaos.sh`，脚本内容是 `insmod /data/chaos/sup.ko chaos_sup`
再 `dd` 读状态/写 boot frame（`installer/chaos_installer.lua:411-423`）。
原生插件不在这条脚本里逐个加载，而由 sup 启动后扫描插件目录再 `insmod`
（`installer/chaos_installer.lua:419-420`）。插件失败隔离的脚本写法见
`docs/PLUGIN-STAGE1-FRAMEWORK.md:112-130`（`if insmod ...; then` 而不是 `&&` 链）。

link 的加载路径因此是：

```text
/data/rc.d/chaos.sh
  ├─ insmod /data/chaos/chaos_link.ko chaos_link   ← 新增，必须排在 sup 前
  ├─ insmod /data/chaos/sup.ko chaos_sup
  └─ dd if=/dev/chaos of=...（现有 boot frame）
```

这一步需要改安装器生成的脚本；本轮按约束**没有改**，只记录为下一步。

## 2. 本 spike 的构建/加载路径

新增独立入口 `supervisor/link/build.sh`：

```sh
sh supervisor/link/build.sh
# 或
CHAOS_FIRMWARE=10p-3.101.043 sh supervisor/link/build.sh
```

它做这些事（与已验证的 C 模块同口径）：

1. 取 `symbol/<target>/firmware.h` 与 `tools/merge_sections.ld`；
2. `clang --target=arm-none-eabi ...` 编 `link_status.c`、`link.c`；
3. `ld.lld -r -u module_initialize -u module_main -u link_ctor -T merge_sections.ld`
   链成 `supervisor/link/chaos_link.ko`；
4. 调 `tools/verify_chaos_ko.py` 做通用 ELF 校验；
5. 用 `llvm-nm` 检查 `module_initialize/module_main/link_ctor/link_read/link_write/g_data_anchor`。

产物加载方式：

```sh
insmod /data/chaos/chaos_link.ko chaos_link
dd if=/dev/chaos_link bs=192 count=1 of=/tmp/link_status.bin
```

**本轮没有执行 build.sh**（按 lead 的停止指令），所以产物不存在，
也没有经过加载器/真机验证。

## 3. BT 所有权：真正的缺口

### 3.1 现有 bridge 并不是“独占蓝牙适配器”

`supervisor/bridge/bridge.c` 的实际做法：

- 用固件里已存在的小米私有 L2 连接链：hook 连接对象的 `conn[3]` 回调，
  把自己的 `receive` 换进去，停用时恢复 `L2_RX`（`bridge.c:63-101`）。
- 另开一条标准 SPP 服务：SCN 19、私有 UUID、最多 1 连接
  （`android_radio.inc:5`、`docs/CHAOSCONNECT-ANDROID.md:81`）。
- 用 BT loop / owner loop 上的固件定时器驱动收发（`bridge.c:154-158,191-195`），
  通过 `bt_spp_server_start` 注册服务（`android_radio.inc:237-260`），
  再用命名 pipe 读写（`android_radio.inc:382-388,152-196`）。

所以“占 BT”不是调用 `bt_adapter_register` 抢适配器，而是**占住这条私有 L2 回调
和 SCN19 服务**。这也解释了为什么它可以和系统蓝牙栈共存，但**不能和另一个
同样 hook 的模块共存**。

### 3.2 共存/冲突风险

- **L2 回调节点只有一个**：`attach()` 找到连接后直接 `conn[3] = receive`
  （`bridge.c:91-101`）。如果 link 和 sup 都 attach，后 attach 的覆盖前一个；
  任何一个 stop 都会把 `conn[3]` 恢复成 `L2_RX`，把另一个也摘掉。
- **SCN19 只有一个 server**：两者都用 SCN 19 + 同一 UUID
  （`android_radio.inc:5,257-260`；`docs/CHAOSCONNECT-ANDROID.md:81`）。
  第二个 `bt_spp_server_start` 预期失败，失败码会被当成“载波不可用”。
- **任务组不能重复**：`docs/CHAOSCONNECT-ANDROID.md:111` 明确写
  “不得在系统 btmain 组重复创建，故使用独立任务，避免原 SPP app 槽冲突”。
  link 若自己起 BT 服务，必须复制这套独立任务组做法，不能复用 sup 的。
- 现有 sup bridge **默认关闭**（`supervisor/src/bridge_cfg.rs:3-6`），
  所以 spike 期“link 单独占”在默认配置下不冲突；一旦用户在设置页打开
  ChaosConnect bridge，就会和 link 抢同一个回调/SCN。

**迁移规则（必须写死）**：同一时刻只能有一个 BT owner。
L-03/L-06 完成前，link 不应在 sup bridge 可能启用的情况下抢 SCN19；
要么 link 先不接 BT（只做状态/恢复包入口），要么 sup 侧强制 bridge 关闭并由
状态块/文件标志互斥。不要靠“谁先 attach 谁赢”。

### 3.3 缺失的 7 个 BT/SPP 地址

`symbol/10p-3.101.043/firmware.h` 里已审计的 BT 符号只有
`bt_adapter_get_instance`、`bt_adapter_register/unregister`、
`bt_adapter_get_state/scan_mode`、`bt_get_pairing_state`、
`bt_l2cap_connect`、`bt_pair_*`（`firmware.h:14-22`）。
但 `android_radio.inc` 实际用的 SPP 入口是 7 个**原始地址**，没有进符号表：

| 地址 | 用途 | 代码位置 | 文档 |
|---|---|---|---|
| `0x0c3af1a9` | 独立分配 0xd4 client、IPC 接收与当前任务组注册 | `android_radio.inc:238` | `CHAOSCONNECT-ANDROID.md:92` |
| `0x0c3b14d1` | SPP app 注册（回调表 2/3 槽） | `android_radio.inc:244` | `CHAOSCONNECT-ANDROID.md:93` |
| `0x0c3b152d` | server start（UUID/SCN/最大连接） | `android_radio.inc:259` | `CHAOSCONNECT-ANDROID.md:94` |
| `0x0c3a9cad` | 连接 SPP proxy 的命名 pipe | `android_radio.inc:384` | `CHAOSCONNECT-ANDROID.md:99` |
| `0x0c3a9a75` | read start（native 借用回调） | `android_radio.inc:182` | `CHAOSCONNECT-ANDROID.md:100` |
| `0x0c3a9bfd` | 异步 write + 完成回调 | `android_radio.inc:194` | `CHAOSCONNECT-ANDROID.md:101` |
| `0x0c3aa051` | 关闭 native pipe、异步释放 | `android_radio.inc:153` | `CHAOSCONNECT-ANDROID.md:101` |

另外还有 `0x0c3b1589`（server stop）和 `0x0c3b1625`（按地址/port 断开），
如果 link 要能干净停服务，也一并需要（`android_radio.inc:225,214`）。

**风险点**：

- 这些地址只在 `android_radio.inc` 里以裸常量存在，`symbols.json` 只有 136 个
  已审计条目，不含它们；直接复制等于把“未审计 ABI”搬进新模块。
- `bt_adapter_get_instance` 在 `firmware.h:14` 是 `0x0CA40F69`，而
  `android_radio.inc:238` 用的是 `0x0c3af1a9`。两者**不是同一个地址**；
  文档把后者解释为“独立 client/任务组注册”（`CHAOSCONNECT-ANDROID.md:92`），
  但符号名与语义没有在目标资料里对齐。link 要用 7 个地址，必须先解决这个歧义。
- `clock_gettime` 是已审计地址（`firmware.h:29`，`0x0C201FE1`），
  但 C 侧 `struct timespec` 用 `{i64 sec; i32 nsec; i32 pad}`（仿
  `supervisor/src/fw_api/capture.rs:23-31`）在 C 模块里的 ABI 未单独验证；
  取不到时状态块如实回 0，不影响节点可用。

## 4. Sup 崩溃隔离测试方法

### 4.1 测试矩阵

| 场景 | 操作 | 期望 |
|---|---|---|
| A：只有 link | 启动前把 `sup.ko` 改名/移走，脚本只 insmod link | `/dev/chaos_link` 存在；192B 读出 magic/version 正确；`state=READY`、`reg_rc=0`、`bt_state=UNSUPPORTED`；uptime 递增 |
| B：link + sup 正常 | 两个都加载 | `/dev/chaos` 与 `/dev/chaos_link` 同时存在；互不覆盖；status 各自可读 |
| C：sup 加载失败 | 放一个故意坏的 `sup.ko`（例如截断/错误固件指纹），脚本仍先加载 link | link 的节点和状态 **不受影响**；sup 不出现；设备正常开机 |
| D：sup 运行中崩溃 | **仅模拟器/受控环境**：让 sup 触发 fault 或 `rmmod` | link 仍在；但当前 link 没有 BT，所以“App 仍能 HELLO”**无法验证**，只能验证节点/状态存活 |
| E：BT 所有权 | link 先占 SCN19，再启动 sup 并打开 bridge | 预期 bridge 启动失败或抢走回调；必须先定义互斥，当前不建议测 |

### 4.2 关键约束

- **真机不要 `rmmod`**：`chaos_sup` 在 launcher 链上注册过页面，`rmmod` 会让
  回调悬空，切表盘崩（`docs/ARCHITECTURE.md:144`、`docs/INSTALL.md:69`）。
  真机只能用“不加载/加载失败”模拟，运行中崩溃只在模拟器做。
- 安装器体检应**分别**读 `/dev/chaos` 与 `/dev/chaos_link`；不要用“读不到
  `/dev/chaos`”推断整机没 Chaos。
- 判活不能只看 `insmod` 返回 0；必须读状态块 `magic/version/state/reg_rc`
  （与 `docs/PLUGIN-STAGE1-FRAMEWORK.md:142` 的结论一致）。

### 4.3 目前能测到哪一步

本 spike 的 link 没有 BT，也没有恢复包，所以：

- **能测**：节点注册、192B 布局、状态字段、sup 不存在时 link 仍在；
- **不能测**：App HELLO、收包、写 A/B、重启、崩溃后重连。

“sup 崩后仍能 HELLO”是 L-01 的验收条件，当前**未达成**，不要对外声称。

## 5. 最小可行范围（本 spike 实际做了什么）

源码在 `supervisor/link/`：

| 文件 | 内容 |
|---|---|
| `link_status.h` | 192B 状态块 ABI：magic/version/state/protocol/bt_state/last_error/slot/recovery/uptime + caps/pending_slot/收发计数/last_cmd/reg_rc/flags/reserved；所有偏移用 `LINK_STATUS_OFF_*` 固定并有 `_Static_assert` |
| `link_status.c` | 纯数据初始化/状态迁移，不调用固件，可 host 编译 |
| `link.c` | fops（open/close/read/write）、ctor 注册 `/dev/chaos_link`、`module_initialize`/`module_main`、卸载反注册；read 返回 192B；write 校验 16B 命令帧后对恢复命令返回 `-ENOSYS` |
| `build.sh` | 独立 C 模块构建入口；不改 `tools/build_ko.sh` |

明确**没有做**：

- 没有 BT/SPP 载波；`bt_state` 固定上报 `LINK_BT_UNSUPPORTED`，`caps` 只置
  `STATUS`（注册成功后加 `DEV_NODE`），不置 `BT/RECOVERY/AB`。
- 没有恢复包 BEGIN/WRITE/COMMIT/APPLY/ABORT 的真实处理；所有恢复命令返回
  `-38`，状态块 `recovery` 保持 `IDLE`。
- 没有 A/B 写入、启动选择器、重启、文件操作、LVGL/插件/VM。
- 没有读 `/data/chaos/boot/`，所以 `slot` 是 `LINK_SLOT_UNKNOWN`，不猜测。

## 6. 失败退路

按 [27-落地实施计划](27-落地实施计划.md) §4.4 的约束：

1. **如果 link 能加载、能建节点，但独立占 BT 不可行**
   → 退回“加固现有 bridge”：在 sup 里补状态块/心跳/错误计数，安装器做体检；
   明确告知“无法抗主模块崩溃”。这条路成本最低，但恢复闭环不成立。
2. **如果 SCN19 被系统/其它模块占用**
   → link 不做 SPP；只保留 `/dev/chaos_link` 状态与恢复包入口，由安装器/NSH
   在“设备还能开机”时修复。仍比现在多一层独立状态，但不能远程恢复。
3. **如果 link 与 sup 的 L2 hook 无法互斥**
   → 迁移期 link 不接私有 L2，只接 SPP；sup bridge 强制关闭；
   等 L-06 把 sup 改成 link 客户端后再合并。
4. **如果加载器拒绝新的 C 模块**
   → 对照已验证的 fetch/plugin 产物：ELF 头、section 形状、重定位类型、
   `.data` 非零锚点、`.init_array` 非空逐项比；不要用 `fix_ko_layout.py`
   去“修”一个 C 模块（C 模块走的是 `tun_module.ld`/`merge_sections.ld` 路线，
   不是 Rust 的 `fix_ko_layout` 路线）。
5. **如果固件更新导致地址失效**
   → guard 按版本/指纹拒绝加载旧 link，设备正常开机；安装器提示装匹配版本
   （28 文档 §3.1）。不要把“能加载”当成“功能可用”。

## 7. 已创建文件、命令与结果

### 7.1 文件

| 路径 | 状态 |
|---|---|
| `supervisor/link/link_status.h` | 新增 |
| `supervisor/link/link_status.c` | 新增 |
| `supervisor/link/link.c` | 新增 |
| `supervisor/link/build.sh` | 新增 |
| `tools/test_link_status.py` | 新增 |
| `docs/LINK-SPIKE.md` | 本文 |

**未修改**：`supervisor/src/**`、`installer/**`、`tools/build_ko.sh`、
`tools/build.py`、`tools/build_plugin.py`、`symbol/**`、`dist/**`。
未提交 git、未 push。

### 7.2 已执行的验证

```sh
python tools/test_link_status.py
```

结果：

```text
header: size=192 fields=17
probe: cc=.../clang.exe
compiled layout: size=192, all field offsets match
PASS: link status ABI 192B layout OK
```

它做了什么：

- 解析 `link_status.h` 的 `LINK_STATUS_SIZE`、版本、17 个 `LINK_STATUS_OFF_*`；
- 用宿主机 clang 编译“真实头文件 + 真实 `link_status.c` + 探针”，
  探针里的 `_Static_assert(offsetof(...))` 与运行期 `offsetof` 双重校验；
- 校验 `link_status_init` 后的 magic/version/protocol/state/bt_state/slot/recovery/caps，
  以及状态迁移、uptime、空指针 valid=0。

### 7.3 未执行的验证

| 项 | 原因 |
|---|---|
| `sh supervisor/link/build.sh` 直接执行 | 当前 DSH 沙箱下 `sh` 建 signal pipe 被拒；已用等价 clang/ld.lld 命令手工复验，见 7.4 |
| `insmod` / `/dev/chaos_link` | 无真机；模块已交叉编译，但未加载 |
| App HELLO / 收包 / A/B / 重启 | link 未实现 BT 与恢复协议 |
| 多模块共存/崩溃隔离 | 需真机或模拟器；本轮只做静态调研 |

### 7.4 Lead 复验（2026-12-01）

绕过 Git Bash（当前沙箱 `sh` 的 signal pipe 被拒），直接用 `.tools` 的 clang/ld.lld 执行 build.sh 里的同一条命令：

```text
clang --target=arm-none-eabi ... -c link_status.c/link.c
ld.lld -r -u module_initialize -u module_main -u link_ctor -u link_module_entry \
  -T tools/merge_sections.ld -o supervisor/link/chaos_link.ko ...
```

结果：

- `chaos_link.ko` 生成成功，**2652 B**；ELF OK，零未定义符号，`.init_array` 存在。
- 初次链接有 1 条 `R_ARM_TARGET1 (38)`；新增 `tools/normalize_ko_relocs.py` 归一化为 `R_ARM_ABS32 (2)`，与 `build_plugin.py`/`chaos-fetch` 同规则。
- 归一化后 `verify_chaos_ko.py` 通过：重定位只剩 `{2: 21}`，静态加载内存 876 B。
- `supervisor/link/build.sh` 已接入归一化步骤；脚本本身在当前沙箱仍因 `sh` 限制不能直接跑，这是环境问题，不是构建逻辑失败。

仍未验证：真机 `insmod`、`/dev/chaos_link` 节点、BT 所有权。

## 8. 缺失符号与风险清单

1. **7 个 BT/SPP 原始地址未进符号系统**（见 §3.3）；另有 stop/disconnect 两个。
2. **`bt_adapter_get_instance` 地址歧义**：`firmware.h` 的 `0x0CA40F69` vs
   `android_radio.inc` 的 `0x0c3af1a9`；在目标资料里没有对齐，必须补证据。
3. **SCN19 / L2 回调单 owner**：link 与 sup bridge 不能同时接；sup bridge 默认关，
   但用户可打开。迁移期必须有硬互斥。
4. **独立任务组**：BT 服务不能复用系统 btmain 组（`CHAOSCONNECT-ANDROID.md:111`）；
   link 还没有实现任务创建。
5. **模块入口语义未真机确认**：本骨架同时导出 `.init_array` ctor、
   `module_initialize`、`module_main`，并保证幂等；但 Vela 实际调用哪条、
   是否两条都调，需要真机日志确认。
6. **`clock_gettime` C ABI**：地址已审计，`timespec` 形状仿 Rust 实现，
   C 侧未单独验证；失败时 uptime 为 0，不影响节点。
7. **加载器 `.data` 非零锚点**：已按 `native_sdk/module.inc:112` 放
   `g_data_anchor`，但未构建验证。
8. **无 `rmmod` 语义**：link 的 `link_uninit` 只是形式上的反注册；
   真机不应依赖运行中卸载。
9. **内存**：状态块 192B、fops 64B、其余很小；但本模块未构建，实际
   `.text/.bss/装载体积` 没有测量。参考上限：C 模块 `MAX_LOADED_SIZE=65536`、
   `MAX_BSS_SIZE=24576`（`chaos-fetch/build.py:112-113`），不是硬性内核限制。
10. **安装器/启动脚本未改**：link 目前不会被开机加载，需下一步把它插到
    `insmod chaos_sup` 之前。

## 9. 建议下一步（按优先级）

1. **先把 `supervisor/link/build.sh` 跑通**：在正常（非沙箱）环境执行，
   确认 ET_REL / 零未定义 / `.init_array` / `.data` / 体积；再用
   `verify_chaos_ko.py` 的结果作为基线。
2. **补 BT/SPP 符号**：把 §3.3 的 7+2 个地址按目标资料流程登记（或明确标注
   “reference/未审计”并给出反汇编证据）；解决 `0x0CA40F69` vs `0x0c3af1a9`
   的语义歧义。没有这一步，link 不能声称“独立占 BT”。
3. **实现最小 BT 载波**：以 `bridge.c` + `android_radio.inc` 为蓝本，搬 SCN19
   服务、pipe 读写、独立任务组；状态机推进 `bt_state`；先只做 HELLO/状态，
   不做文件/插件。
4. **定义恢复包协议与 A/B**：按 27 文档 §4.3 的 BEGIN/WRITE/COMMIT/APPLY/
   STATUS/ABORT，配合 `/data/chaos/boot/` 选择器与 guard；每步更新
   `recovery/slot/pending_slot/received_bytes/expected_bytes`。
5. **启动脚本与安装器**：link 先于 sup；guard 不匹配时不 insmod；安装器体检
   分别读两个节点。
6. **崩溃隔离矩阵**：按 §4.1 跑 A/B/C，D 只在模拟器；通过后再谈
   “sup 崩后 App 仍能 HELLO”的验收。

## 10. 证据索引

- 模块注册/生命周期：`supervisor/src/lib.rs:131-205`、
  `plugins/native_sdk/module.inc:247-303`
- C 模块构建：`tools/build_plugin.py:34-53,238-244`、
  `chaos-fetch/build.py:392-404`、`tools/merge_sections.ld:17-71`、
  `tools/verify_chaos_ko.py:13-66`
- Rust 主模块构建：`tools/build_ko.sh:117-145`
- 安装器加载脚本：`installer/chaos_installer.lua:411-423`
- BT/SPP 载波：`supervisor/bridge/bridge.c:8-16,63-101,154-217`、
  `supervisor/bridge/android_radio.inc:5,152-196,237-260,382-388`
- BT 地址与任务组约束：`docs/CHAOSCONNECT-ANDROID.md:81-111`
- 多模块共存/真机内存：`docs/PLUGIN-STAGE2-VERIFY.md:68`
- 失败隔离脚本：`docs/PLUGIN-STAGE1-FRAMEWORK.md:112-130`
- 无 `rmmod`：`docs/ARCHITECTURE.md:144`、`docs/INSTALL.md:69`
- 计划与退路：`docs/27-落地实施计划.md` §4.1/§4.4、
  `docs/28-多设备与固件升级策略.md` §3.1

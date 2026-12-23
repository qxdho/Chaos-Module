# LINK-BT-STAGE1：只验证 `bt_client_create` 的最小模块

> 状态：**主机交叉编译 + ELF 校验通过；未在真机加载，未验证任何 BT 行为。**
> 本文给的是“可回退的单点真机测试”步骤，不是产品功能说明。
> 证据等级：client 构造与 task_spawn 均为 **L2**（对 .043 真实字节的 host 仿真 +
> 静态反汇编），**无 L3**。见 `docs/BT-SYMBOL-AUDIT.md`、`docs/BT-PROBE-RESULTS.md`。

## 0. 这一版做什么、不做什么

stage 1 只做一件事：在**独立 NuttX task** 里调用一次 `bt_client_create`
（`0x0C3AF1A9`），记录“对象是否非空”，然后让该任务常驻。

明确不做：

- 不注册 SPP app、不起 server、不 open pipe、不收发任何字节；
- 不注册/注销 adapter，不读也不改系统 adapter 单例（btmain 所有）；
- 不释放 client 对象，不提供 stop/unload；回收方式是重启。
- `bt_state=2` 只表示 **client 对象构造成功**，**不代表 SPP 载波可用**；
  `caps` 不会置 `LINK_CAP_BT`。

## 1. 文件

| 文件 | 作用 |
|---|---|
| `supervisor/link/bt_addresses.h` | 手写过渡头：`LINK_BT_CLIENT_CREATE`、task_spawn/spawnattr 地址、证据等级与使用边界。**不改** `symbol/` / `firmware.h`。 |
| `supervisor/link/link_bt.h` | stage 1 接口：`link_bt_stage1_init()`、只读快照 `link_bt_snapshot()`、`LINK_BT_STAGE` 默认值。 |
| `supervisor/link/link_bt.c` | 提交 worker task；worker 里调构造，成功后 usleep 常驻。 |
| `supervisor/link/link.c` | 仅当 `LINK_BT_STAGE>=1` 时在 ctor 末尾启动；read() 把 BT 快照并入状态块。stage 0 行为不变。 |
| `supervisor/link/build.sh` | 支持 `LINK_BT_STAGE=0/1`（默认 0）；stage 1 才编译并链接 `link_bt.o`。 |

`link_bt_state` 的值与 `link_status.h` 的 `LINK_BT_*` 同数值：

| 值 | 含义 |
|---|---|
| 0 `LINK_BT_DOWN` | stage 1 模块已加载，但 BT 单元尚未启动 |
| 1 `LINK_BT_BINDING` | task 已提交，等待 worker 执行构造 |
| 2 `LINK_BT_READY` | client 对象构造成功且非空（**仅此含义**） |
| 3 `LINK_BT_FAULT` | 构造失败（`last_error` 为负 errno）或 task 创建失败 |
| 4 `LINK_BT_UNSUPPORTED` | stage 0 构建；没有编入 BT 单元 |

stage 1 的诊断附加字段放在 192B 状态块的 `reserved[0..2]`（偏移 `0x40/0x44/0x48`）：

- `0x40` = `client_nonnull`（1 = 指针非空）
- `0x44` = `spawn_pid`（task_spawn 返回值，>0 表示任务已创建）
- `0x48` = BT 单元的 `last_error`（负数 errno；0 = 无错误）

这些不是 ABI 契约，下一阶段可移除或改义；`reserved` 其余字段仍为 0。

## 2. 构建与主机验证结果

```sh
# stage 0（默认，完全等价于旧行为：bt_state=UNSUPPORTED）
# 默认输出 dist/<target>/link/chaos_link-stage0.ko
sh supervisor/link/build.sh

# stage 1（编入 link_bt.c）
# 默认输出 dist/<target>/link/chaos_link-stage1.ko
LINK_BT_STAGE=1 sh supervisor/link/build.sh
```

本轮实际结果（`.043`，SHA-256 `519307...56ec`）：

| 产物 | 文件大小 | 静态加载内存 | 未定义符号 | 重定位 |
|---|---:|---:|---|---|
| `dist/10p-3.101.043/link/chaos_link-stage0.ko` | 5624 B | 3009 B（.text 2452 / .rodata 293 / .data 4 / .bss 256 / .init_array 4） | **无** | `{2: 45}` |
| `dist/10p-3.101.043/link/chaos_link-stage1.ko` | 6580 B | 3383 B（.text 2784 / .rodata 307 / .data 8 / .bss 280 / .init_array 4） | **无** | `{2: 55}` |

两者 `verify_chaos_ko.py` 均通过：ET_REL / EM_ARM / `.text` 非空 / `.init_array` 存在 /
重定位只有 `R_ARM_ABS32`。`llvm-nm -u` 两个产物都没有任何未定义符号。

构建说明：当前 DSH 沙箱里 `sh.exe` 创建 signal pipe 被拒
（`fatal error - couldn't create signal pipe, Win32 error 5`，与
`docs/LINK-SPIKE.md` §7.3 记录的环境限制相同），因此本轮是用 `build.sh` 内的
**同一组 clang/ld.lld 参数**手工执行并产出上述两个 `.ko`；`build.sh` 的逻辑本身
未在沙箱内直接跑通。

## 3. 真机测试步骤

`/dev/chaos_link` 是 link 自己的节点；测试包只在**本次安装会话**加载 link，
不写 `/data/rc.d/chaos.sh`，所以重启后不会自动加载。

### 3.0 安装器测试包（推荐）

已经产出基于现有 1.2.48 的测试容器：

```text
dist/10p-3.101.043/chaos-installer-10p-3.101.043-v1.2.48-link-stage1.bin
```

它把 `chaos_link-stage1.ko` 作为可选资源放进容器；安装器会：

1. 部署 `chaos_link.ko` 到 `/data/chaos/`；
2. 在 `insmod chaos_sup` 之后、当前会话里 `insmod chaos_link`；
3. 环境检查页显示“连接模块: BT 正常/失败/已加载(状态异常)”；
4. **不**把 link 写进 `rc.d`。重启后 link 不加载，不会 bootloop。

装完后打开安装器“环境检查”，看“连接模块”一行即可；需要原始 192B 时再按 3.1 的 `dd`/`od` 读。

### 3.1 单次手动加载（备选）

1. 推送 stage 1 产物到设备（文件名任意，下面用 `chaos_link.ko`）：

   ```sh
   # 在设备 NSH 里确认文件到位；不要覆盖 chaos_sup.ko
   ls -l /data/chaos/chaos_link.ko
   ```

2. 加载（**只加载 link，不加载/不重启 sup**）：

   ```sh
   insmod /data/chaos/chaos_link.ko chaos_link
   ```

3. 读 192B 状态块：

   ```sh
   dd if=/dev/chaos_link bs=192 count=1 of=/tmp/link.bin
   hexdump -C /tmp/link.bin
   # 没有 hexdump 时：od -An -tx4 /tmp/link.bin
   ```

4. 判读（偏移为十六进制）：

   | 偏移 | 字段 | stage 1 期望 |
   |---|---|---|
   | `0x00` | magic | `43 4C 4E 4B`（"CLNK"） |
   | `0x04` | version | 1 |
   | `0x08` | state | 2 = READY（节点已注册） |
   | `0x10` | bt_state | 1（创建中）→ 2（成功）或 3（失败） |
   | `0x14` | last_error | 成功为 0；失败为负 errno（如 -12） |
   | `0x24` | caps | `0x3`（STATUS + DEV_NODE）；**不会**含 `0x4`(BT) |
   | `0x38` | reg_rc | 0 |
   | `0x40` | reserved[0] | 1 = client 指针非空 |
   | `0x44` | reserved[1] | task_spawn 的 pid，>0 |
   | `0x48` | reserved[2] | 同 BT last_error |

   成功判据：`state=2`、`bt_state=2`、`last_error=0`、`reserved[0]=1`、
   `reserved[1]>0`、`caps=0x3`。看到 `bt_state=1` 说明 worker 还没跑完，
   隔几百毫秒再读一次即可（模块不会卡住节点）。

5. 失败判读：`bt_state=3` 时看 `last_error`/`reserved[2]`：
   - `-12`：构造返回 0（分配失败，构造函数已自行清理）；
   - 其它负值：task_spawn 或 spawnattr 返回的错误，模块节点仍可用。

### 3.2 重启验证（可选，必须带退路）

只有确实需要验证“开机后的行为”时才做，且**先完成 3.1**：

1. 在 `/data/rc.d/chaos.sh` 的 `insmod ...sup.ko` **之前**增加一行
   （设备端临时修改，不进仓库）：

   ```sh
   if insmod /data/chaos/chaos_link.ko chaos_link; then :; fi
   ```

2. 重启，按 3.1 第 3-4 步读状态。
3. 验证完**删除这一行**。不要把它带进正式安装器。

> 风险提示：如果 stage 1 在开机早期崩溃且这一行已写进 `rc.d`，设备可能反复重启。
> 没有 3.1 的单次加载结果，不要做 3.2。测试包默认不写 `rc.d`，不会自动加载。

## 4. 回退

1. 运行时加载的场景：**重启**即可；模块不持久化，重启后 `/dev/chaos_link` 消失。
2. 临时改过 `/data/rc.d/chaos.sh` 的场景：删除上面那行 → 重启。
3. 文件层面：删除 `/data/chaos/chaos_link.ko`（或改回 stage 0 产物），重启。
4. 不要在真机上依赖 `rmmod`：模块没有热卸载语义，worker 常驻且持有 client；
   `link_uninit` 只反注册节点，不会停 worker。

## 5. 风险清单（未验证项，按严重度）

1. **全部 L2，无真机证据**：`bt_client_create` 的参数/返回/自释放来自 host 仿真；
   task_spawn/spawnattr 来自 `docs/NSH-SPAWN.md` 的 host 静态+执行证据。
   真机上是否黑屏、是否拖慢蓝牙、是否与系统 BT 冲突，**没有任何实证**。
2. **任务组常驻**：构造函数按当前任务组注册 IPC 接收；worker 必须常驻，
   否则任务组消失后已注册的接收回调可能指向死组。worker 用 `usleep` 常驻，
   没有退出路径 —— 这是 stage 1 刻意的所有权边界，不是可交付设计。
3. **对象泄漏**：client（0xd4）与 worker 任务栈（0x8000）都只分配不释放，
   重启回收。长期驻留会累积；本测试只允许装一次、验证一次。
4. **未验证 ABI 细节**：0xd4 对象布局、`client` 能否作为后续 SPP 调用的
   adapter 形参、真实 radio/adapter 是否可用，均未验证。
5. **与 sup 的潜在冲突**：本阶段不碰 SPP/L2 回调，理论上不与 sup bridge 抢资源；
   但构造本身会建 IPC 接收，是否影响系统 btmain 未验证。测试时建议不要同时打开
   ChaosConnect 的蓝牙开关。
6. **真机崩溃不可自动恢复**：如果加载即崩，靠重启恢复；不要写进 `rc.d` 后再试。
7. **构建环境**：`build.sh` 在本沙箱无法直接执行（sh signal pipe 被拒），
   两个产物由同一组 clang/ld.lld 参数手工产出；换环境后应重跑 `build.sh` 复核。

## 6. 下一步（本阶段之外）

1. 真机单点通过（`bt_state=2`、`reserved[0]=1`、无崩溃/黑屏）后，才考虑在
   `docs/BT-SYMBOL-AUDIT.md` §2 记录一次 L3。
2. 再谈 `app_register` / `server_start(19,uuid,1)`：先补单 owner 互斥，再单独测。
3. `bt_pipe_close` 与在途 write 的竞态仍是最高风险项（L1），未因本阶段改善。

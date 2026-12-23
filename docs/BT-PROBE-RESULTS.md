# BT 探测结果补充：client 构造 / pipe open / pipe close（仿真，L1→L2）

目标固件：Xiaomi Band 10 Pro / p67 / `10p-3.101.043`，AP SHA-256
`519307675665e4866d722a8119a98589c397b614ac3294cb87bfc86de45756ec`（脚本内校验）。
新增脚本：`tools/probe_link_bt.py`。**未修改** `tools/probe_connect_radio_abi.py`
或任何生产代码/安装器/符号文件；未 commit / push。

证据等级沿用 `docs/BT-SYMBOL-AUDIT.md`：L3 真机、L2 仿真+静态、L1 静态记录、L0 未验证。
**本轮最高只到 L2。仿真通过 ≠ 真机通过。**

## 0. 运行命令与结果

```powershell
.tools\python\python.exe projects\Chaos-Module\tools\probe_link_bt.py
```

- 镜像查找顺序：`$VELA_AP_BIN` → `research/firmware-3.101.043/043_ABI/executables/raw_arm_thumb/vela_ap.bin`
  → 工作区 `.tools/firmware/vela_ap_3.101.043.bin`（本机命中第三个）。
- 反汇编：**未装 Capstone**（`import capstone` 失败），改为把镜像切片包成最小 ELF32
  ET_REL，用 `.tools/llvm/*/bin/llvm-objdump.exe --triple=thumbv7m-none-eabi` 静态反汇编。
  无新增第三方依赖。
- 动态执行：复用 `tools/probe_nsh_spawn.py` 的 `Machine`/seam（原文件未改），
  Unicorn 执行真实 .043 字节。
- 结果：`PASS static …` + `PASS dynamic …`，退出码 0。

## 1. 逐地址：原等级 → 新等级

| 地址 | 语义 | 原等级 | 新等级 | 依据 |
|---|---|---|---|---|
| `0x0c3af1a9` | BT IPC client 构造 | L1 | **L2** | 见 §2.1 |
| `0x0c3a9cad` | 命名 pipe open | L1 | **L2** | 见 §2.2 |
| `0x0c3aa051` | 异步 pipe close | L1 | **L2**（部分） | 见 §2.3，仍有"无法断言"项 |

## 2. 断言明细

### 2.1 `0x0c3af1a9`（Thumb 入口 `0x0c3af1a8`）

静态（真实字节）：

- 首部即 `movs r0,#0xd4; bl 0xc1f90bc`（分配器），随后 `bl 0xc3ac5e8`（IPC 客户端建立）、
  `bl 0xc2093ec`（取当前任务/任务组）、`bl 0xc3b17a4`（注册接收）。
- 失败路径 `bl 0xc3ac53c` + `bl 0xc1f8ff8`（释放）后返回 0。

仿真断言（全部通过）：

1. **参数个数 = 0**：无实参调用即可返回；无寄存器前置条件。
2. **返回值**：返回刚分配对象的指针（非 0）；分配失败时返回 0。
3. **分配大小 = 0xd4**：断言分配器收到的 `r0` 恰为 `0xd4`；这为
   `docs/CHAOSCONNECT-ANDROID.md:92` 的"0xd4 client"注释提供了**执行证据**（此前只是注释）。
4. **写回调/注册**：`0xc3b17a4` 的 `arg0` 等于新 client 指针（内部按任务组注册接收）。
5. **是否释放**：成功路径 `free` 调用次数 = 0；注册失败（`0xc3b17a4` 返回 1）时
   对**同一指针**释放一次并返回 0 —— 即"失败自清理，成功不释放"。

仍无法断言：client 内部字段布局（0xd4 之外的偏移含义）、真实 radio/adapter 是否可用、
真实任务组与 FD 继承（`0xc2093ec` 被做成 seam，返回固定 TASK）。

### 2.2 `0x0c3a9cad`（Thumb 入口 `0x0c3a9cac`）

静态：`r0`(loop)/`r1`(path) 先做 NULL 检查→错误日志；分配 `0x258` 句柄；
`strb 0,[handle+0x24d]`；`bl 0xc2e178c`(uv 初始化)；或上 bit0；再分配 `0x38` 请求；
`str r9,[req+0x30]`、`str r8,[req+0x34]`、`str handle,[req]`；`bl 0xc2e1a30`(connect)；
`bl 0xc3c42a4`；返回 handle。

仿真断言（全部通过）：

1. **参数个数 = 4**：`(void *loop, const char *path, void *ready_cb, void *cookie)`，
   与 `android_radio.inc:384` 调用写法一致（此前只是"按调用点倒推"）。
2. **NULL 保护**：`loop==0` 或 `path==0` 时返回 NULL 且**不分配**（无崩溃）。
3. **两次分配 0x258 + 0x38**，顺序固定；`0x38` 请求结构 +0/null 时走错误并释放句柄。
4. **返回值 = pipe 句柄**（第一次分配的指针）。
5. **回调/cookie 落位**：`req+0x00=handle`、`req+0x30=ready_cb`、`req+0x34=cookie`；
   `path` 字符串原样转发到 connect。
6. 无同步 `free`：打开成功后句柄一直存活到 close。

仍无法断言：真实 libuv pipe 连接成功/失败（`0xc2e178c`/`0xc2e1a30` 是 seam）、
`ready_cb` 是否/何时被真正回调、路径在真机上是否存在、跨任务组能否打开。

### 2.3 `0x0c3aa051`（Thumb 入口 `0x0c3aa050`）

静态：`cbz r0` → NULL 直接返回；`bl 0xc2db98c` 查"是否正在关闭"，
非 0 → 只记日志返回；否则 `bl 0xc3a9b6c`(按句柄清理)、`str r4,[r4]`(自链)、
`bl 0xc2db874`(uv_close 语义，第二参为 Thumb 关闭回调)。

仿真断言（全部通过）：

1. **参数个数 = 1**：`void bt_pipe_close(void *pipe)`。
2. **NULL 安全**：`pipe==0` 时不调用清理、不调用 uv_close（纯 no-op）。
3. **关闭路径**：清理回调收到同一 pipe 一次；随后把 pipe 与一个 Thumb 关闭回调交给
   异步关闭；并在句柄首字写回自身（关闭中标记）。
4. **不同步释放**：`free` 调用次数 = 0 —— 句柄生命周期归 libuv 关闭回调，
   与 `android_radio.inc:154` 的设计注释一致（这是**观察到的行为**，不是"安全"的证明）。
5. **重复关闭被拒**：正在关闭的句柄再 close 不会再次清理/再次 uv_close。

**无法断言（明确标注）**：`0x0c3aa051` 在**还有在途 write** 时调用的真实先后关系与
是否 UAF/双重释放 —— 关闭是异步的，真正的释放发生在 libuv 关闭回调里，
本次仿真没有执行那一段（需要 libuv 事件循环 seam 或真机）。因此
`BT-SYMBOL-AUDIT.md` §2 第 6 条"最容易崩的一条"**仍未关闭**。

## 3. `0x0CA40F69` vs `0x0c3af1a9`：入口反汇编对比

| | `0x0CA40F69` | `0x0c3af1a9` |
|---|---|---|
| 入口指令 | `b480 push {r7}` / `4b03 ldr r3,[pc,#0xc]` / `af00 add r7,sp,#0` / `6818 ldr r0,[r3]` / `4770 bx lr` | `b5f0 push {r4-r7,lr}` / `b085 sub sp,#0x14` / `20d4 movs r0,#0xd4` / `bl 0xc1f90bc`(分配) … |
| 字面量 | `@0x0ca40f78 = 0x2013DBE4` | 无（固定大小常量 `0xd4`） |
| 行为 | **读一个 RAM 槽并返回**，无分配、无 IPC、无副作用 | **分配 0xd4 + 建 IPC + 取任务组 + 注册接收**，失败自释放 |
| 判定 | **系统全局 adapter 单例 getter**（`core_bt_adapter_instance`） | **私有 client/adapter 构造函数** |

**关键交叉证据**：模块初始化 `0x0CA40ED4` 先 `bl 0x0c3af1a8`，把返回值 `str` 到
`0x2013DBE4`，随后调用 `0x0c3af26c` / `0x0c3af3e8` / `0x0c3af4f4`。
即：**构造函数产出的对象被写进 getter 读取的同一个槽**。脚本把这三条都做成了断言
（字面量 == `0x2013DBE4`、初始化里出现 `c3af1a8/c3af26c/c3af3e8/c3af4f4`）。

结论：`0x0CA40F69` 是 getter，`0x0c3af1a9` 是构造；**两者不可互换、不可同名**
（`docs/BT-SYMBOL-AUDIT.md` §3 的判定由 L1 升为 L2 支撑）。系统初始化路径自己调用
构造并把结果发布为全局单例，说明"私有 client 结构"与"系统 adapter 结构"是同一类型 ——
但**所有权**仍不同（系统那份归 btmain）。

## 4. 对 Link 独立占 BT 的结论

- 三个 L1 地址全部升到 L2：**参数个数、返回语义、分配大小、回调落位、释放时机**
  从"猜"变成"对真实字节断言过"。`bt_client_create` / `bt_pipe_open` /
  `bt_pipe_close` 三个建议符号名（`BT-SYMBOL-AUDIT.md` §4）现在有 L2 依据。
- **仍未具备"独立占 BT"的证据条件**：本轮全部是 host 仿真，没有一次真机执行；
  最危险的两点（`close` 与在途 write 的竞态、真实 libuv/radio 行为）依然空白。
- 因此：可以进"手写过渡头 + L2 注释"层（`supervisor/network/include/bt_addresses.h`），
  **仍不能进 `reviewed.json` / `firmware.h`**（门槛是真机 L3 + 036 对照）。
- 不要用 `0x0CA40F69` 拿系统 adapter 去 register/start SPP：那是 btmain 的所有权，
  跨所有权使用风险高于新建私有 client。

## 5. 缺的真机验证（按风险排序）

1. `bt_pipe_close` 在**在途 write** 时调用的行为（本轮明确"无法断言"，崩溃风险最高）。
2. `bt_client_create()` 单点真机调用：只打印返回指针，不注册服务，看是否崩溃/黑屏。
3. 构造在 `chaos.connect`、pipe I/O 在 BT loop：任务组/FD 是否共享（仿真用 seam 固定，
   未验证）。
4. `bt_pipe_open` 连接真实路径成功/失败与 `ready_cb` 触发时机。
5. SPP server start/stop 幂等与互斥（`0x0c3b152d` 等，属既有 L2，仍需 L3）。

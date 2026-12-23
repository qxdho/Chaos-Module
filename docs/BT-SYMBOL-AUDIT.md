# BT/SPP 原始地址审计（Link 独立载波前置）

目标固件：Xiaomi Band 10 Pro / p67 / `10p-3.101.043`，AP SHA-256
`519307675665e4866d722a8119a98589c397b614ac3294cb87bfc86de45756ec`。

- 范围：`supervisor/bridge/android_radio.inc`、`supervisor/bridge/bridge.c`、
  `supervisor/src/connect_radio.rs`、`supervisor/src/fw_api/fwaddr.rs`、
  `symbol/10p-3.101.043/*`、`docs/CHAOSCONNECT-ANDROID.md`、`docs/LINK-SPIKE.md` §3、
  `docs/BTPAN-ABI.md`、`tools/probe_connect_radio_abi.py`、`tools/fwauto/out/raw-addresses.json`。
- 方法：只读。本工作区**没有** `vela_ap.bin`（镜像不在仓库内），所以本次无法新增反汇编，
  结论全部来自仓库既有证据 + 对证据等级的重新判定。
- 未改动任何代码、符号文件、安装器；未 commit / push。

## 证据等级定义

| 级 | 名称 | 含义 |
|---|---|---|
| **L3** | 真机 | 在实体 3.101.043 手环上跑通并有回读/日志。 |
| **L2** | 仿真+静态 | `tools/probe_connect_radio_abi.py` 在 Unicorn 上执行**该固件真实字节**，只把堆、libuv、IPC 服务做成 seam；参数/返回/生命周期被断言。 |
| **L1** | 静态记录 | 只有反编译记录或代码注释，无仿真断言、无真机。 |
| **L0** | 未验证 | 仓库内找不到任何独立证据，仅被调用点"用出来过"。 |

**结论先行：这 9 个地址目前最高只到 L2，一个都没有 L3。**
`docs/CHAOSCONNECT-ANDROID.md:134` 明确写着尚未与实体 Android 手机配对；
`docs/CHAOSCONNECT-DELIVERY-RESULTS.md:12` 也说明本轮未操作实体手环。

## 1. 逐地址事实表

调用点行号均指 `supervisor/bridge/android_radio.inc`；原型为**调用点实际写法**，
不是固件符号原型。

| # | 地址 | 语义 | 调用点 | 调用点原型 / 返回值 | 线程与所有权 | 等级 |
|---|---|---|---|---|---|---|
| 1 | `0x0c3af1a9` | 私有 BT 客户端构造（文档：分配 0xd4 client、建 IPC 接收、按当前任务组注册） | `:238` -> `radio_adapter` | `void *(*)(void)` | 在 `chaos.connect` 任务里创建；返回对象被当作 `adapter` 形参传给后续所有 BT/Spp 调用；**代码从不释放** | L1 |
| 2 | `0x0c3b14d1` | SPP app 注册，回调表 2=连接状态、3=proxy | `:244` -> `radio_app` | `void *(*)(void *adapter, const uint32_t *cbs)` | 同上任务；返回 `app` 对象，**从不注销/释放** | L2（`:16-18` 断言只转发 `(adapter,0,cbs)` 并返回 app） |
| 3 | `0x0c3b152d` | SPP server start，IPC `0xf4` | `:259` | `int(*)(void*,void*,uint16_t scn,const void*uuid,uint8_t maxconn)` -> 0 成功 | 同上；成功后 `radio_server=1`，仅在 `:257-261` 置于 `chaos.connect` 任务 | L2（`:19-29` 断言 UUID@+4、SCN@+24、maxconn@+26、返回 0） |
| 4 | `0x0c3b1589` | SPP server stop，IPC `0xf5` | `:225` | `int(*)(void*,void*,uint16_t scn)` | 同上；只在 `radio_server` 为 1 时调一次 | L2（`:30-31` 断言 cmd `0xf5`、SCN@+4） |
| 5 | `0x0c3b1625` | 按地址+port 断开 SPP 连接，IPC `0xf7` | `:214` | `int(*)(void*,void*,const uint8_t addr[6],uint16_t port)` | 同上；来自 `radio_disconnect_pending` 一次性队列 | L2（`:36-38` 断言 addr@+4..10、port@+10 LE） |
| 6 | `0x0c3a9cad` | 按命名 pipe 路径打开 SPP pipe | `:384` | `void*(*)(void*loop,const char*path,void*ready_cb,void*cookie)` | **BT loop**（`BT_LOOP` 定时器 `cc_radio_tick`）；返回 pipe 存 `radio_pipe` | L1 |
| 7 | `0x0c3a9a75` | pipe read start（native 借用缓冲，回调后释放） | `:182` | `int(*)(void*pipe,uint16_t max,void*read_cb,void*arg)` | BT loop；读回调 `radio_read` 也在 BT loop | L2（`:81-88` 断言 2400B 分配、借用缓冲在回调返回后被 free） |
| 8 | `0x0c3a9bfd` | pipe 异步 write + 完成回调 | `:194` | `int(*)(void*pipe,void*buf,uint32_t len,void*done_cb)` | BT loop；`radio_write_busy` 保证同一时刻仅一笔在途 | L2（`:76-80` 断言 uv_write 单 buffer、完成回调 `(pipe,buf,status)`、req 被释放） |
| 9 | `0x0c3aa051` | 关闭/异步释放 native pipe | `:153` | `void(*)(void*pipe)` | BT loop；`radio_close()` 在清空 `radio_pipe` 后调用 | **L1**（探测脚本没有覆盖它） |

参考已审计锚点（对照组，说明仿真覆盖范围）：
`0x0c3ac47d` sendrecv（IPC 通道）、`0x0c3af3e9` `bt_adapter_register`、
`0x0c3af4f5` `bt_adapter_get_state`、`0x0c3b5699` get_scan_mode、
`0x0c3af64d` set_scan_mode、`0x0c3afda1` bond 查询、`0x0c3affa3` create bond、
`0x0c3a9581` UUID 格式化 —— 均在 `tools/probe_connect_radio_abi.py` 内被真实字节执行。
**注意：第 6、9 条不在这张覆盖表里，第 1 条也不在。**

## 2. 能确定 / 只是猜测

### 可确定（有可复现断言）
- 第 2/3/4/5/7/8 条的**参数个数、字节布局、IPC 命令字、返回值语义**：仿真脚本对真实
  指令逐条断言，且与调用点写法一致（`probe_connect_radio_abi.py:16-44,76-88`）。
- 第 3 条的 UUID 是 20 字节、字段序 `{16,0x414f5301,0x80004348,0x00014a10,0x43434e31}`，
  与 `android_radio.inc:258` 的 `uuid[5]` 完全相同（`:19-27` 交叉验证）。
- 服务通道 19 + max_connection=1 + 私有 UUID，且不动 miwear 的通道 5
  （`:45-47` 断言 stock 回调槽在别名 `0x2cd4b9c0`）。
- 这些入口都是 Thumb callable：调用点写奇数地址，脚本用 `addr-1` 执行（`:16` 等）。
- 停止路径**不完整**（静态可确定）：`cc_radio_service` 只调 server stop（`:225`），
  从不调用 `bt_adapter_unregister`/释放 `radio_adapter`/`radio_app`；
  重新使能时 `radio_app` 仍非空，SPP app 不会重新注册。这是现有 sup 的行为，
  Link 若照抄会把同样的问题带过去。

### 只是猜测（必须标注"未验证"）
1. **"0xd4 client"这个大小**只出现在 `docs/CHAOSCONNECT-ANDROID.md:92` 和
   `supervisor/network/include/bt_addresses.h:8-10` 的注释里，没有任何结构体断言。
2. **第 1 条返回的对象可以当 `adapter` 用**：这是 `android_radio.inc` 的用法
   （`:238` 之后一路当第一个实参）。`bt_addresses.h:8-10` 说它"owns its socket and
   native receive/event-loop task"，而 `docs/BTPAN-ABI.md:10` 说 sendrecv 用的是
   `adapter+0x30` 的连接 —— 说明该固件里"adapter"很可能就是 IPC client 结构本身。
   但"client 结构 == adapter 结构"没有逐字段证据，**未验证**。
3. **第 1 条注册到"当前任务组"**：`docs/CHAOSCONNECT-ANDROID.md:111` 有这句
   （并警告不得在 btmain 组重复创建）。当前创建点在 `chaos.connect` 任务
   （`supervisor/src/connect_radio.rs:21-29`），但 pipe 读写跑在 **BT loop**
   （`bridge.c:138-158`），两者是否同一任务组、FD 表是否共享，**未验证**；
   `docs/BTPAN-ABI.md:36` 已经要求"确认 worker task 是否继承 btmain 所属任务组的 FD 表"。
4. **回调实参个数/顺序**：`radio_spp_state`（5 参）与 `radio_spp_proxy`（6 参）的
   签名是从调用点倒推的，仿真只验证了注册转发，**没有**触发一次真实回调。
   首参 `cookie` 在代码里被丢弃（`:131-136`），所以"cookie 就是第 1 个参数"也未证实。
5. **第 6 条 open 失败返回 NULL、成功返回 pipe**：L1，无断言。
6. **第 9 条在还有在途 write 时调用是否安全**：`:154` 的注释只是设计意图
   （"Outstanding native writes keep radio_output until their completion"），
   没有任何释放顺序/双重释放的证据，**未验证**，且这是最容易崩的一条。
7. **`bt_spp_server_start` 第二个实例的失败行为**：预期"失败并返回错误码"
   （`LINK-SPIKE.md:137-139`），但从未实测；也可能挂起或覆盖。

## 3. `bt_adapter_get_instance` 的两个地址

| | `0x0CA40F69` | `0x0c3af1a9` |
|---|---|---|
| 目标资料 | `firmware.h:14`、`reviewed.json:130-148`、`firmware.ld:8`、`firmware.rs:13` | 全部缺失；只在 `raw-addresses.json:164` 以 `role=reference` 出现 |
| 审核状态 | `APPROVED` / `exact-target-reviewed` / `STATIC_RECOVERED`，证据 `EVID-BT-1043-ADAPTER-001` + `EVID-FW-MATCH-ENSEMBLE-1036-1043` | 无记录 |
| 原型 | `void *()` | 调用点按 `void *(*)(void)` 用 |
| 代码区 | `0x0CA4xxxx`（与 `app_lookup 0x0CA69935`、`app_install 0x0CA6A30D` 同一片"应用/SDK 包装"区） | `0x0C3Axxxx`（与 `bt_adapter_register/get_state/set_scan_mode` 同一片 BT 核心区） |
| 语义（判定） | **系统全局 adapter 实例的 getter**。与 `core_bt_adapter_instance = 0x20126738`（`firmware.h:32`）配对：极可能就是读这个 RAM 槽再返回。**该"读槽"细节未验证** | **另一个函数**：按当前任务组**新建**一个私有 BT IPC client/adapter 实例（构造，不是 getter） |
| 所有权 | 系统（btmain）所有，调用者不得 register/unregister/改 scan mode | 模块自己所有；正是为了不碰系统 SPP app 槽才需要它 |
| 036 对照 | `0x0CA28771`（`symbol/10p-3.101.036/firmware.ld:5`），同样在 `0x0CA2/0xCA4` 区 | 036 的符号表里没有对应名字可对照 |

**建议（明确）**
1. **不要**把 `bt_adapter_get_instance` 的地址改成 `0x0c3af1a9`，也**不要**把
   `0x0c3af1a9` 命名成 `bt_adapter_get_instance`。两者是"取全局单例"与"造私有实例"
   的区别，混名会直接导致所有权判断错误。
2. Link 要独立占 BT，应当用 `0x0c3af1a9`（私有实例），**不要**用 `0x0CA40F69`
   去拿系统 adapter —— 拿到的对象归 btmain，拿它去 `bt_adapter_register` /
   `bt_spp_server_start` 属于跨所有权使用，风险高于新建私有实例。
3. 若将来确实需要读系统 adapter 状态，用 `0x0CA40F69`，只读，且不得传给任何
   register/unregister/SPP 入口；在代码注释里写死"system-owned, read-only"。

## 4. 建议的统一符号名与"能否进目标资料"

建议名（沿用现有 `bt_*` / `BT_*` 风格，`CHAOS_SYM_` 前缀由生成器加）：

| 地址 | 建议符号名 | 建议原型 |
|---|---|---|
| `0x0c3af1a9` | `bt_client_create`（别名注释：private adapter/client 构造） | `void *bt_client_create(void)` |
| `0x0c3b14d1` | `bt_spp_app_register` | `void *bt_spp_app_register(void *client, const uint32_t *callbacks)` |
| `0x0c3b152d` | `bt_spp_server_start` | `int bt_spp_server_start(void *client, void *app, uint16_t scn, const void *uuid20, uint8_t maxconn)` |
| `0x0c3b1589` | `bt_spp_server_stop` | `int bt_spp_server_stop(void *client, void *app, uint16_t scn)` |
| `0x0c3b1625` | `bt_spp_disconnect` | `int bt_spp_disconnect(void *client, void *app, const uint8_t addr[6], uint16_t port)` |
| `0x0c3a9cad` | `bt_pipe_open` | `void *bt_pipe_open(void *loop, const char *path, void *ready_cb, void *cookie)` |
| `0x0c3a9a75` | `bt_pipe_read_start` | `int bt_pipe_read_start(void *pipe, uint16_t max, void *read_cb, void *arg)` |
| `0x0c3a9bfd` | `bt_pipe_write` | `int bt_pipe_write(void *pipe, void *buf, uint32_t len, void *done_cb)` |
| `0x0c3aa051` | `bt_pipe_close` | `void bt_pipe_close(void *pipe)` |

**能否进目标资料：现在不能进 `reviewed.json` / `firmware.h`。** 理由：
- `reviewed.json` 的条目要求 `approval_state=APPROVED` + `evidence_ids` +
  `exact-target-reviewed` + `verification_level`（`reviewed.json:130-148` 的字段形状）；
  这些地址没有 evidence id，最高只到 L2，且第 1/6/9 条连 L2 都没有。
- `firmware.h` 是生成物（首行 "Generated by tools/firmware_symbols.py; do not edit"），
  只能通过 `reviewed.json` 重新生成；直接改 `firmware.h` 会在下次生成时被覆盖。
- 现有 `supervisor/network/include/bt_addresses.h` 已经是"人工维护、带取证注释、
  不在生成物里"的先例，可作为**过渡层**：把上表放进这类手写头，注释写清
  证据等级（L2/L1）与"不得跨所有权使用"。这是本轮建议的最小动作。
- 升级到 `reviewed.json` 的门槛建议：真机通过（L3）+ 036 对应地址/函数存在性对照
  + 所有权与线程契约成文。`fwaddr.rs:12-16` 的迁入规则（"另一台机器上的独立证据"）
  也对这批地址适用，不能只靠注释。

**顺带发现的第二处漂移（不属于本次 9 个地址，但同属 BT 符号可信度）**：
`firmware.h:21` 的 `bt_pair_display_reply = 0x0C3AFF65`，而
`supervisor/network/include/bt_addresses.h:19` 与 `docs/BTPAN-ABI.md:18,109-111`
用的是 `0x0C3B008D`（`0x0C3B008C|1`）。两者都在 `APPROVED` 记录里，但仓库内
两种写法并存，至少有一处是错的。Link 若要用 `pair display reply`，必须先定这一条。

## 5. Link 独立占 BT 的结论

**结论：技术上可行，但目前不具备"独立占 BT"的证据条件；不要按现在的 7+2 个裸地址
直接搬到 link。**

- 现有 sup 的"占 BT"不是抢 adapter，而是：hook 私有 L2 的 `conn[3]` 回调
  （`bridge.c:91-101`）+ 独占 SCN19 的 SPP server（`android_radio.inc:257-260`）
  + 命名 pipe 读写（`:384`）。所以真正的排他资源是 **L2 回调节点**和 **SCN19 server**，
  两者都是单例（`LINK-SPIKE.md:134-139`）。
- sup bridge **默认关闭**（`supervisor/src/bridge_cfg.rs:5-7`），所以 spike 期默认
  不冲突；一旦用户打开 bridge 就会和 link 抢同一回调/通道。
- SPP 载波路径**从未在真机跑过**（`docs/CHAOSCONNECT-ANDROID.md:134`），所以
  "link 独立占 BT 后 App 仍能 HELLO"这件事目前没有任何实证，不能对外声称。

### 还缺的证据/测试（按风险排序）
1. `0x0c3aa051`（pipe close）与在途 write 的先后关系 —— 崩溃风险最高，L1。
2. `0x0c3af1a9` 返回对象的真实布局，以及它能否安全作为 register/server 的
   `client/adapter` 实参 —— 决定整套调用是否类型正确，L1。
3. 任务组/FD 继承：构造在 `chaos.connect`，pipe I/O 在 BT loop，是否同一组。
4. `bt_spp_server_start` 重复注册的失败行为（返回错误 vs 挂起 vs 抢走）。
5. 停止路径：`bt_spp_server_stop` + `bt_spp_disconnect` + `bt_pipe_close` 的
   幂等性与顺序；现有 sup 没有 unregister/free，不能作为正确性参考。
6. 回调实参布局（slot 2/3）在真机上的实际触发。

### 最小验证步骤（从便宜到贵，每步都能独立失败）
0. **先写互斥**：单一 BT owner 标志（文件/状态位），保证 sup bridge 与 link
   不会同时 attach。真机 BT 测试前必须存在，不靠"谁先 attach 谁赢"。
1. **主机仿真补两口**（半天内）：在 `tools/probe_connect_radio_abi.py` 增加
   `0x0c3af1a9`（需要 allocator + 任务组 seam）与 `0x0c3aa051`
   （需要 uv_close / free seam）的断言。只能升到 L2，但能把"参数个数/释放顺序"
   从猜变成断言。
2. **静态补证**（有镜像时）：对 `vela_ap.bin`（SHA `519307...`）反汇编
   `0x0c3af1a8`、`0x0c3a9cac`、`0x0c3aa050`，记录字段偏移与调用序；
   同时查 036 镜像里是否有同构函数，确认不是版本特例。
3. **真机单点**（不夹在配对流程里）：link 只调 `bt_client_create()`，打印返回指针，
   不注册任何服务，观察是否崩溃/黑屏。**这是从
   `supervisor/network/include/bt_addresses.h:21-23` 的教训来的：单点、可回退、
   不许和别的调用混在一起。**
4. **真机服务起停**：sup bridge 关闭时，`app_register` + `server_start(19,uuid,1)`
   返回 0；再 `server_stop` 返回 0；重复 start 应干净失败。
5. **真机互斥/冲突**：link 先占 SCN19，再打开 sup bridge，期望 sup 明确报错
   （错误码进 `radio_error_stage`），而不是双方都"看起来成功"。
6. **真机数据面**：实体 Android 用 `createRfcommSocketToServiceRecord` 连上，
   单向收发 → 双向 → 带在途 write 的 close → 重连。

只有第 4/5/6 步都过，才能把 9 个地址提升为 L3 并考虑写入目标资料。

## 6. 证据索引

| 事实 | 位置 |
|---|---|
| SPP app 注册 / server start-stop / disconnect / pipe read-write 的仿真断言 | `tools/probe_connect_radio_abi.py:16-44`、`:59-88` |
| 9 个裸地址的全部调用点与上下文 | `tools/fwauto/out/raw-addresses.json`（`role=reference`，`reviewed_alias` 仅 `bt_adapter_register` 有值） |
| 已审计 BT 符号 | `symbol/10p-3.101.043/firmware.h:14-22,32-34`；`reviewed.json:126-228` |
| 136 条已核验导出、无一条 SPP/pipe | `symbol/10p-3.101.043/manifest.json`、`reviewed.json`（grep `spp\|pipe\|bluetooth` 无命中） |
| "独立 0xd4 client / 当前任务组" | `docs/CHAOSCONNECT-ANDROID.md:92,111,134`；`supervisor/network/include/bt_addresses.h:8-10` |
| 私有 IPC client 构造的先例与黑屏教训 | `supervisor/network/include/bt_addresses.h:7-23` |
| adapter 区/`adapter+0x30` 连接 | `docs/BTPAN-ABI.md:10,16,36` |
| L2 单例回调 / SCN19 单例 | `supervisor/bridge/bridge.c:91-101`；`docs/LINK-SPIKE.md:134-150` |
| 停止路径缺 unregister/free | `supervisor/bridge/android_radio.inc:211-232`（全文无 `0x0c3af451`） |
| bridge 默认关闭 | `supervisor/src/bridge_cfg.rs:5-7` |
| 未上真机 | `docs/CHAOSCONNECT-ANDROID.md:134,160,212`；`docs/CHAOSCONNECT-DELIVERY-RESULTS.md:12` |

> 本报告只做审计与建议。若要改符号，正确路径是补 `reviewed.json` 证据后重新生成
> `firmware.h`/`firmware.ld`/`firmware.rs`，不要手改生成物；本轮未执行。

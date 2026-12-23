/* SPDX-License-Identifier: AGPL-3.0-only
 *
 * chaos_link stage 1 的 BT 地址过渡头。
 *
 * 为什么单独一份：
 *   - 这些地址目前**只有 L2 证据**（真机字节的 host 仿真断言 + 静态反汇编），
 *     没有 L3 真机证据，因此不能进 `symbol/<target>/firmware.h`
 *     （那是 tools/firmware_symbols.py 的生成物，手改会被覆盖），
 *     也不能进 `reviewed.json`。见 docs/BT-SYMBOL-AUDIT.md §4。
 *   - 本文件是**手写、带出处、可整体删除**的过渡层；stage 1 只用到
 *     client 构造与 task_spawn 两族地址，不涉及 SPP / pipe。
 *
 * 证据等级（定义见 docs/BT-SYMBOL-AUDIT.md）：
 *   - `LINK_BT_CLIENT_CREATE`：L2。tools/probe_link_bt.py 对 .043 真实字节
 *     执行并断言：0 参数、分配 0xd4、成功返回对象且不自释放、注册失败时
 *     对同一指针释放一次并返回 0。见 docs/BT-PROBE-RESULTS.md §2.1。
 *   - task_spawn / spawnattr 族：L2（host 静态+执行），出处
 *     docs/NSH-SPAWN.md 与 `supervisor/src/fw_api/fwaddr.rs:158-163`
 *     （NSH_TASK_SPAWN / NSH_ATTR_* 的**唯一真源**，本文件只是把同一批
 *     数值抄成 C 可用的过渡常量，并在下面用 _Static_assert 钉住漂移）。
 *   - 全部 **没有真机验证（无 L3）**。不要在任何文档/提交里说“已验证”。
 *
 * 使用边界：
 *   - client 构造必须在**独立 NuttX task** 里调用，不能从 insmod/ctor 线程
 *     直接调用：它按当前任务组注册 IPC 接收（docs/CHAOSCONNECT-ANDROID.md:111）。
 *   - 不得拿本文件任何常量去 register/unregister SPP、起 server 或 open pipe；
 *     stage 1 只做构造。
 *   - 不得把 `LINK_BT_CLIENT_CREATE` 当成 `CHAOS_SYM_BT_ADAPTER_GET_INSTANCE`
 *     （0x0CA40F69）：后者是系统单例 getter，所有权归 btmain。
 */
#ifndef CHAOS_LINK_BT_ADDRESSES_H
#define CHAOS_LINK_BT_ADDRESSES_H

#include <stdint.h>

/* ---- BT client 构造（stage 1 唯一一个 BT 调用） ------------------------- */

/* Thumb 入口。镜像里的记录是 0x0C3AF1A8，调用点写 `|1` 置 Thumb 位；
 * 0x0C3AF1A9 本身已经是奇数，这里仍按 `even | 1` 写，避免抄成偶数。 */
#define LINK_BT_CLIENT_CREATE (UINT32_C(0x0C3AF1A8) | UINT32_C(1))

/* ---- SPP app 注册 / server start（stage 2） ---------------------------- */

/* 0x0c3b14d1：SPP app register，参数 (adapter, callbacks[4])，返回 app。
 * 0x0c3b152d：SPP server start，参数 (adapter, app, scn, uuid, maxconn)，0=成功。
 * 证据：tools/probe_connect_radio_abi.py 对 .043 真实字节断言；等级 L2。
 * 第 2/3 个回调槽分别是连接状态和 proxy path。 */
#define LINK_BT_SPP_APP_REGISTER UINT32_C(0x0C3B14D1)
#define LINK_BT_SPP_SERVER_START UINT32_C(0x0C3B152D)
#define LINK_BT_SPP_SERVER_STOP  UINT32_C(0x0C3B1589)
/* 0x0c3af3e9：把 adapter 注册到 GAP/配对回调。现有 android_radio 在
 * app register 之后、server start 之前调用；Link 也需要，否则 SPP server
 * 可能返回 0 但系统侧没有可连接的 SPP 服务记录（真机表现为 RFCOMM 超时）。 */
#define LINK_BT_ADAPTER_REGISTER UINT32_C(0x0C3AF3E9)
#define LINK_BT_SPP_SCN 19u

/* 20 字节 UUID：43434e31-0001-4a10-8000-4348414f5301。
 * 与 supervisor/bridge/android_radio.inc:258 完全一致。 */
#define LINK_BT_SPP_UUID_W0 16u
#define LINK_BT_SPP_UUID_W1 UINT32_C(0x414F5301)
#define LINK_BT_SPP_UUID_W2 UINT32_C(0x80004348)
#define LINK_BT_SPP_UUID_W3 UINT32_C(0x00014A10)
#define LINK_BT_SPP_UUID_W4 UINT32_C(0x43434E31)

/* ---- SPP pipe（stage 3） ---------------------------------------------- */

/* BT loop 全局槽：0x201259e4 里的指针即 libuv loop。与 bridge.c:16 的
 * BT_LOOP 一致。 */
#define LINK_BT_LOOP_ADDR UINT32_C(0x201259E4)

/* 0x0c3a9cad：按命名 pipe 打开 SPP；0x0c3a9a75：开始读；
 * 0x0c3a9bfd：异步写；0x0c3aa051：关闭/异步释放。
 * 均为 L1→L2（probe_link_bt.py 对真实字节断言），无 L3。 */
#define LINK_BT_PIPE_OPEN UINT32_C(0x0C3A9CAD)
#define LINK_BT_PIPE_READ_START UINT32_C(0x0C3A9A75)
#define LINK_BT_PIPE_WRITE UINT32_C(0x0C3A9BFD)
#define LINK_BT_PIPE_CLOSE UINT32_C(0x0C3AA051)

/* ---- task_spawn 与 spawnattr（创建独立 worker task） -------------------- */
/* 来源：supervisor/src/fw_api/fwaddr.rs:158-163（043 档）。
 * 原型与 20 字节 attr 布局见 docs/NSH-SPAWN.md §“可调用入口”/“spawn attributes”。
 * 注意 attr+0x10 是 stackaddr，必须保持 NULL；flags 不是 stackaddr。 */

#define LINK_BT_TASK_SPAWN       UINT32_C(0x0C209771) /* (name,entry,actions,attr,argv,envp) -> pid / 负 errno */
#define LINK_BT_ATTR_INIT        UINT32_C(0x0C1EA725) /* (attr*) -> 0 / 正 errno */
#define LINK_BT_ATTR_FLAGS       UINT32_C(0x0C1EA781) /* (attr*, u32 flags)，写 attr+0 */
#define LINK_BT_ATTR_PRIORITY    UINT32_C(0x0C1EA7A1) /* (attr*, const u32 *priority) */
#define LINK_BT_ATTR_STACK       UINT32_C(0x0C1EA7C5) /* (attr*, u32 bytes) */
#define LINK_BT_ATTR_DESTROY     UINT32_C(0x0C1EA7E1) /* (attr*) -> 0 */

/* 常驻 worker 的节拍。与 supervisor/src/connect_radio.rs 的 worker 同款：
 * 任务入口里循环 usleep，不退出，任务组因此一直存在。来源同上。 */
#define LINK_BT_USLEEP           UINT32_C(0x0C1F5D0D) /* (u32 usec) */

/* 043 上 stock caller 用的取值（docs/NSH-SPAWN.md:32,41-48）：
 * priority=100、flags=4（应用指定优先级）、栈 0x8000。栈由系统分配，
 * 不计入模块静态加载体积。 */
#define LINK_BT_TASK_PRIORITY    UINT32_C(100)
#define LINK_BT_TASK_FLAGS       UINT32_C(4)
#define LINK_BT_TASK_STACK       UINT32_C(0x8000)

/* 与 firmware.h 的重叠项：TASK_SPAWN 已在生成物里，钉住两边不许漂移。
 * firmware.h 由 build.sh 的 `-include` 强制引入；单独 host 编译本头时跳过。 */
#ifdef CHAOS_SYM_TASK_SPAWN
_Static_assert(LINK_BT_TASK_SPAWN == CHAOS_SYM_TASK_SPAWN,
               "LINK_BT_TASK_SPAWN drifted from CHAOS_SYM_TASK_SPAWN");
#endif

#endif /* CHAOS_LINK_BT_ADDRESSES_H */

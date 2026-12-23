/* SPDX-License-Identifier: AGPL-3.0-only
 *
 * chaos_link BT 单元：stage 1 只验证 bt_client_create；stage 2 再注册
 * SPP app / 起 SCN19 server。两阶段都不 open pipe、不收发字节。
 *
 * 本阶段**不做**的事（明确写死，避免下一层误读）：
 *   - 不 open pipe、不收发任何字节（stage 2 只到 server start）；
 *   - 不注册/注销 adapter，不碰系统 adapter 单例（btmain 所有）；
 *   - 不释放 client 对象。
 *
 * 状态机（数值与 link_status.h 的 LINK_BT_* 一致）：
 *   0 LINK_BT_DOWN     未启动（stage 0 编译进来时也走 UNSUPPORTED=4，不是这个）
 *   1 LINK_BT_BINDING  已提交 task_spawn，worker 还没跑完构造
 *   2 LINK_BT_READY    **仅表示 client 对象构造成功且非空**，不代表 SPP 载波可用；
 *                      caps 不会置 LINK_CAP_BT
 *   3 LINK_BT_FAULT    构造失败（last_error 为负 errno）或 task 创建失败
 *
 * 编译开关 LINK_BT_STAGE：默认 0（不编本单元）；1=client_create；
 * 2=client_create + SPP app register + server start。
 */
#ifndef CHAOS_LINK_BT_H
#define CHAOS_LINK_BT_H

#include <stdint.h>

#include "link_status.h"

#ifndef LINK_BT_STAGE
#define LINK_BT_STAGE 0
#endif

/* 只读快照：调用方拿到的是拷贝，不持有模块内部指针。 */
struct link_bt_status {
    uint32_t bt_state;       /* LINK_BT_* */
    int32_t last_error;      /* 负 errno；0 = 无错误 */
    uint32_t client_nonnull; /* 1 = client 指针非空；只记录布尔，不导出指针 */
    int32_t spawn_pid;       /* task_spawn 返回的 pid；<=0 表示未创建 */
    uint32_t spp_registered; /* stage2: SPP app 注册成功 */
    uint32_t server_started; /* stage2: SCN19 server start 成功 */
    int32_t server_rc;       /* stage2: server start 返回值（0=成功） */
    int32_t peer_state;      /* stage2: 最近一次 SPP 连接状态回调 */
    uint32_t pipe_ready;     /* stage3: pipe 打开且 read_start 成功 */
    uint32_t pipe_error;     /* stage3: 最近一次 pipe/协议错误（0=无） */
    uint32_t last_op;        /* stage3: 最近处理的 CCN1 opcode */
};

/* 启动 stage 1：提交一个独立 NuttX task，在**该任务**里调用 client_create。
 * 必须在设备节点注册之后、从 ctor/module_main 调用；幂等。
 * 返回 0 = task 已提交（构造结果异步落进 bt_state）；
 * 负值 = 连 task 都没起来（此时 bt_state=FAULT，last_error 同返回值）。
 *
 * 不从调用线程直接调 client_create —— 构造函数按“当前任务组”注册 IPC 接收，
 * 在 insmod 线程里调会绑到加载器的任务组上。 */
int link_bt_stage1_init(void);

/* 拷贝当前状态；out 为空时忽略。 */
void link_bt_snapshot(struct link_bt_status *out);

#endif /* CHAOS_LINK_BT_H */

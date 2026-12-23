/* SPDX-License-Identifier: AGPL-3.0-only
 *
 * chaos_link /dev/chaos_link —— 最小恢复模块骨架（spike）。
 *
 * 本文件只做三件事：
 *   1. 在 .init_array / module_main 里注册 /dev/chaos_link；
 *   2. 让 read() 返回 192 字节 link_status；
 *   3. 对恢复命令明确返回 -ENOSYS，不假装已经能收包。
 *
 * 不包含：BT/SPP 载波、恢复包协议、A/B 写入、启动选择器、重启。
 * 这些留给 L-03..L-06；在它们落地前，状态块的 bt_state 必须是
 * LINK_BT_UNSUPPORTED，caps 不得置 LINK_CAP_BT / LINK_CAP_RECOVERY / LINK_CAP_AB。
 *
 * 构建：sh supervisor/link/build.sh（见同目录 README.md）
 * 加载：insmod /data/chaos/chaos_link.ko chaos_link
 *
 * stage 1（LINK_BT_STAGE=1）额外在 ctor 末尾提交一个独立 task，只调
 * bt_client_create；stage 0 行为与之前完全一致（bt_state=UNSUPPORTED）。
 */
#include <stdint.h>
#include <stddef.h>

#include "link_status.h"
#include "recovery_pkg.h"
#include "link_bt.h"

/* CCN1 帧头 magic（ASCII "CCN1"，小端读作 0x314E4343）。 */
#define LINK_CCN1_MAGIC UINT32_C(0x314E4343)

/* 与 plugins/native_sdk/module.inc 相同的 fops 布局：
 *   +0x00 open  +0x04 close  +0x08 read  +0x0C write
 *   +0x10 seek  +0x14 ioctl  +0x18..1C reserved
 *   +0x20 poll  +0x24..3C tail[7]；总长 0x40。
 * register_driver 的第三个参数是 0666（0x1B6），与固件自带模块一致。 */
struct link_fops {
    void *open, *close, *read, *write;
    void *seek, *ioctl;
    void *reserved[2];
    void *poll;
    void *tail[7];
};

_Static_assert(sizeof(void *) == 4, "ARM32 required");
_Static_assert(sizeof(struct link_fops) == 0x40, "fops size must be 0x40");

struct link_cmd {
    uint32_t magic, cmd, arg0, arg1;
};

_Static_assert(sizeof(struct link_cmd) == 16, "link_cmd must be 16 bytes");

static const char LINK_DEV_PATH[] = "/dev/chaos_link";

static struct link_fops g_fops;
static struct link_status g_status;

/* 043 的 modlib 需要非空 .data 锚点（与 native_sdk/module.inc 同款）。 */
__attribute__((used, section(".data"))) static volatile uint32_t g_data_anchor = 1u;

/* 16 字节定长命令帧的 magic；write 只做校验和记账，不解析恢复负载。 */
static int link_open(void *file)
{
    (void)file;
    return 0;
}

static int link_close(void *file)
{
    (void)file;
    return 0;
}

/* 从固件 clock_gettime(CLOCK_MONOTONIC) 取毫秒。
 * 取不到时返回 0（状态块如实显示 uptime=0，不伪造）。 */
struct link_timespec {
    int64_t sec;
    int32_t nsec;
    int32_t pad;
};

static uint32_t link_now_ms(void)
{
    struct link_timespec ts = {0, 0, 0};
    typedef int (*clock_gettime_fn)(int32_t, struct link_timespec *);
    clock_gettime_fn now = (clock_gettime_fn)(uintptr_t)CHAOS_SYM_CLOCK_GETTIME;

    if (now == 0 || now(1, &ts) < 0) {
        return 0u;
    }
    return ((uint32_t)ts.sec * 1000u) + ((uint32_t)ts.nsec / 1000000u);
}

/* stage 1：把 BT 单元的只读快照并入状态块。
 * 不导出指针本身，只有“非空”布尔；诊断值放 reserved[0..2]，
 * 属于安装器/调试脚本可读、但不进 ABI 契约的临时字段。
 * reserved[0]=client_nonnull  reserved[1]=spawn_pid  reserved[2]=bt last_error
 * reserved[3]=spp_registered  reserved[4]=server_started  reserved[5]=server_rc
 * reserved[6]=peer_state  reserved[7]=pipe_ready  reserved[8]=pipe_error
 * reserved[9]=last_op（stage2/3 诊断；不属于 192B ABI 契约） */
static void link_sync_bt_status(void)
{
#if LINK_BT_STAGE >= 1
    struct link_bt_status bt;
    link_bt_snapshot(&bt);
    g_status.bt_state = bt.bt_state;
    if (bt.bt_state == LINK_BT_FAULT) {
        g_status.last_error = bt.last_error;
    }
    g_status.reserved[0] = bt.client_nonnull;
    g_status.reserved[1] = (uint32_t)bt.spawn_pid;
    g_status.reserved[2] = (uint32_t)bt.last_error;
    g_status.reserved[3] = bt.spp_registered;
    g_status.reserved[4] = bt.server_started;
    g_status.reserved[5] = (uint32_t)bt.server_rc;
    g_status.reserved[6] = (uint32_t)bt.peer_state;
    g_status.reserved[7] = bt.pipe_ready;
    g_status.reserved[8] = bt.pipe_error;
    g_status.reserved[9] = bt.last_op;
#endif
}

static int link_read(void *file, void *buf, uint32_t len)
{
    (void)file;
    if (!buf || len < LINK_STATUS_SIZE) {
        return -22; /* -EINVAL */
    }
    link_status_set_uptime(&g_status, link_now_ms());
    link_sync_bt_status();
    {
        const uint8_t *src = (const uint8_t *)&g_status;
        uint8_t *dst = (uint8_t *)buf;
        uint32_t i;
        for (i = 0u; i < LINK_STATUS_SIZE; ++i) {
            dst[i] = src[i];
        }
    }
    return (int)LINK_STATUS_SIZE;
}

/* 恢复 opcode 分发骨架（CCN1 op 0x74..0x7C）。
 * 本 spike 没有 BT/SCN19 载波、会话状态、staging 和 A/B 写入，
 * 因此所有恢复 op 一律返回 -ENOSYS；不能返回成功，也不能写任何状态位
 * 让上层误以为恢复能力已就绪。0x70..0x73 属于 settings，不在这里分发；
 * 0x7D..0x7F 保留，同样不占用。 */
static int link_recovery_dispatch(uint8_t op)
{
    switch (op) {
    case RECOVERY_OP_HELLO:
    case RECOVERY_OP_INFO:
    case RECOVERY_OP_BEGIN:
    case RECOVERY_OP_WRITE:
    case RECOVERY_OP_COMMIT:
    case RECOVERY_OP_APPLY:
    case RECOVERY_OP_ABORT:
    case RECOVERY_OP_REBOOT:
    case RECOVERY_OP_LOG:
        g_status.last_error = -38; /* -ENOSYS：协议已分配，实现未落地 */
        return -38;
    default:
        g_status.last_error = -38;
        return -38;
    }
}

/* CCN1 帧分发入口。只做最小帧头校验 + opcode 路由，不解析 payload、
 * 不校验 CRC（那些属于后续 CCN1 传输层，见 docs/RECOVERY-PROTOCOL.md §1.1）。 */
static int link_ccn1_dispatch(const uint8_t *frame, uint32_t len)
{
    uint8_t op;

    if (len < 16u) {
        return -22; /* -EINVAL */
    }
    if (frame[4] != 1u || frame[5] > 2u) {
        g_status.last_error = -38;
        return -38; /* 版本/标志不支持，明确拒绝 */
    }
    op = frame[6];
    g_status.last_cmd = op;

    if (RECOVERY_OP_IS_V1(op)) {
        return link_recovery_dispatch(op);
    }
    /* 0x70..0x73 是 sup 的 settings 命令；0x7D..0x7F 保留。 */
    g_status.last_error = -38;
    return -38;
}

/* 恢复命令桩：校验 16B 帧，记录 last_cmd，然后明确拒绝。
 * 返回 -38 = -ENOSYS，调用方据此知道“模块在、功能还没实现”，
 * 不会把“没响应”误判成断连。 */
static int link_write(void *file, const void *buf, uint32_t len)
{
    struct link_cmd cmd;
    const uint8_t *src = (const uint8_t *)buf;
    uint8_t *dst = (uint8_t *)&cmd;
    uint32_t i;

    (void)file;
    if (!buf || len < sizeof(cmd)) {
        return -22; /* -EINVAL */
    }
    for (i = 0u; i < sizeof(cmd); ++i) {
        dst[i] = src[i];
    }
    if (cmd.magic == LINK_CCN1_MAGIC) {
        return link_ccn1_dispatch(src, len);
    }
    if (cmd.magic != LINK_CMD_MAGIC) {
        return -22;
    }

    g_status.last_cmd = cmd.cmd;
    switch (cmd.cmd) {
    case LINK_CMD_PING:
        return (int)sizeof(cmd);
    case LINK_CMD_STATUS:
        return (int)sizeof(cmd);
    case LINK_CMD_BEGIN:
    case LINK_CMD_WRITE:
    case LINK_CMD_COMMIT:
    case LINK_CMD_APPLY:
    case LINK_CMD_ABORT:
    default:
        g_status.last_error = -38; /* -ENOSYS：第一版没有恢复包实现 */
        return -38;
    }
}

/* 加载即执行：Vela 的 insmod 会调用 .init_array；module_main 也调一次，
 * 两处都靠 magic 幂等。 */
static void link_ctor(void) __attribute__((constructor));
static void link_ctor(void)
{
    typedef int (*register_driver_fn)(const char *, const void *, uint32_t, uint32_t);
    register_driver_fn reg;
    int rc;

    if (g_status.magic == LINK_STATUS_MAGIC) {
        return;
    }

    link_status_init(&g_status, LINK_SLOT_UNKNOWN,
#if LINK_BT_STAGE >= 1
                     LINK_BT_DOWN,
#else
                     LINK_BT_UNSUPPORTED,
#endif
                     LINK_PROTOCOL_VERSION);
    g_status.state = LINK_STATE_LOADING;
    g_status.caps = LINK_CAP_STATUS;

    g_fops.open = (void *)link_open;
    g_fops.close = (void *)link_close;
    g_fops.read = (void *)link_read;
    g_fops.write = (void *)link_write;

    reg = (register_driver_fn)(uintptr_t)CHAOS_SYM_REGISTER_DRIVER;
    rc = reg(LINK_DEV_PATH, &g_fops, 0666u, 0u);
    g_status.reg_rc = rc;
    if (rc == 0) {
        g_status.caps |= LINK_CAP_DEV_NODE;
        link_status_set_state(&g_status, LINK_STATE_READY, 0);
    } else {
        /* 注册失败不是死循环的理由：保留节点缺失事实，等安装器读 reg_rc。 */
        link_status_set_state(&g_status, LINK_STATE_FAULT, rc);
    }

#if LINK_BT_STAGE >= 1
    /* stage 1：只提交 BT 构造任务，不接 SPP/server/pipe。
     * 失败不改变节点状态（节点是否可用与 BT 构造是两回事），
     * 错误进 bt_state/last_error/reserved，由 read() 暴露。
     * 这里不能直接调 client_create：必须在独立任务组里构造。 */
    (void)link_bt_stage1_init();
    link_sync_bt_status();
#endif
}

static int link_uninit(void *arg)
{
    typedef int (*unregister_driver_fn)(const char *);
    unregister_driver_fn unreg;
    (void)arg;

    if (g_status.reg_rc != 0 || g_status.state != LINK_STATE_READY) {
        link_status_set_state(&g_status, LINK_STATE_OFFLINE, 0);
        return 0;
    }
    unreg = (unregister_driver_fn)(uintptr_t)CHAOS_SYM_UNREGISTER_DRIVER;
    if (unreg != 0) {
        (void)unreg(LINK_DEV_PATH);
    }
    g_status.caps &= ~LINK_CAP_DEV_NODE;
    link_status_set_state(&g_status, LINK_STATE_OFFLINE, 0);
    return 0;
}

/* NuttX modlib 入口。 */
struct link_mod_info {
    void *uninitializer;
    void *arg;
    const void *exports;
    uint32_t nexports;
};

int module_initialize(struct link_mod_info *m)
{
    link_ctor();
    if (m != 0) {
        m->uninitializer = (void *)link_uninit;
        m->arg = 0;
        m->exports = 0;
        m->nexports = 0u;
    }
    return 0;
}

/* Vela/安装器也可能直接调用 module_main；保持与 chaos_sup 一致的导出。 */
int module_main(void)
{
    link_ctor();
    return 0;
}

/* 仅供调试：让 llvm-nm 能看到入口符号存在。 */
int link_module_entry(void)
{
    link_ctor();
    return 0;
}

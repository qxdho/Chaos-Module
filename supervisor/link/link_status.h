/* SPDX-License-Identifier: AGPL-3.0-only
 *
 * chaos_link 状态块（ABI v1，192 字节 / 48 个 u32 字）。
 *
 * 这是 Link 模块与安装器 / ChaosConnect 之间的**唯一定长 ABI**：
 *   dd if=/dev/chaos_link bs=192 count=1        （读取原始状态块）
 *   read(fd, buf, 192) == 192
 *
 * 约束（与 chaos_sup 的 /dev/chaos 状态块同一套习惯）：
 *   - 固定 192 字节，只增不改；新增字段只能放进 reserved 区或提升 version。
 *   - 所有字段显式 32 位，避免 ARM EABI 的 padding 差异。
 *   - 客户端必须同时校验 magic 与 version；不要只认其中一个。
 *   - 状态块是只读快照，不能作为命令通道；命令走 16 字节定长 write 帧。
 *
 * 字段偏移用 LINK_STATUS_OFF_* 固定下来，并有 _Static_assert 与真实
 * struct 布局双向绑定；tools/test_link_status.py 会编译本头文件复核。
 */
#ifndef CHAOS_LINK_STATUS_H
#define CHAOS_LINK_STATUS_H

#include <stdint.h>
#include <stddef.h>

/* "CLNK"（小端：43 4C 4E 4B） */
#define LINK_STATUS_MAGIC           UINT32_C(0x4B4E4C43)
/* 状态块布局版本。字段增删/改义必须 +1。 */
#define LINK_STATUS_LAYOUT_VERSION  UINT32_C(1)
/* 恢复/命令协议版本。与布局版本独立演进。 */
#define LINK_PROTOCOL_VERSION       UINT32_C(1)

#define LINK_STATUS_SIZE            UINT32_C(192)
#define LINK_STATUS_WORDS           (LINK_STATUS_SIZE / UINT32_C(4))

/* link 生命周期（state）。 */
#define LINK_STATE_OFFLINE          UINT32_C(0) /* 未初始化 / 已注销 */
#define LINK_STATE_LOADING          UINT32_C(1) /* ctor 执行中 */
#define LINK_STATE_READY            UINT32_C(2) /* 节点已注册，可读取 */
#define LINK_STATE_FAULT            UINT32_C(3) /* ctor/注册失败，见 last_error */
#define LINK_STATE_RECOVERY         UINT32_C(4) /* 恢复流程进行中 */

/* BT 所有权/载波状态（bt_state）。第一版只到 UNSUPPORTED。 */
#define LINK_BT_DOWN                UINT32_C(0)
#define LINK_BT_BINDING             UINT32_C(1)
#define LINK_BT_READY               UINT32_C(2)
#define LINK_BT_FAULT               UINT32_C(3)
#define LINK_BT_UNSUPPORTED         UINT32_C(4) /* 本 spike 未接 BT，明确上报 */

/* 恢复流程（recovery）。 */
#define LINK_RECOVERY_IDLE          UINT32_C(0)
#define LINK_RECOVERY_RECEIVING     UINT32_C(1)
#define LINK_RECOVERY_VERIFYING     UINT32_C(2)
#define LINK_RECOVERY_WRITING       UINT32_C(3)
#define LINK_RECOVERY_PENDING_REBOOT UINT32_C(4)
#define LINK_RECOVERY_FAILED        UINT32_C(5)

/* flags（偏移 0x3C）的 v1 语义：不改 192 B 布局，只解释保留位。
 * 与 docs/RECOVERY-PROTOCOL.md §6.3 的映射一致：
 *   idle            -> recovery=IDLE(0)         flags=0
 *   uploading       -> recovery=RECEIVING(1)    flags=0
 *   committed       -> recovery=WRITING(3)      flags=0
 *   pending_reboot  -> recovery=PENDING_REBOOT(4) flags=0
 *   trying          -> recovery=IDLE(0)         flags=TRYING
 *   healthy         -> recovery=IDLE(0)         flags=HEALTHY
 *   rolled_back     -> recovery=IDLE(0)         flags=ROLLED_BACK
 *   failed          -> recovery=FAILED(5)       flags=0
 * sup 健康另置 SUP_OK，guard 匹配置 GUARD_OK；SIGNED_PKG 在 v1 必须为 0。 */
#define LINK_FLAG_TRYING            UINT32_C(0x01)
#define LINK_FLAG_HEALTHY           UINT32_C(0x02)
#define LINK_FLAG_ROLLED_BACK       UINT32_C(0x04)
#define LINK_FLAG_SUP_OK            UINT32_C(0x08)
#define LINK_FLAG_GUARD_OK          UINT32_C(0x10)
#define LINK_FLAG_SIGNED_PKG        UINT32_C(0x20)
#define LINK_FLAGS_V1_KNOWN         (LINK_FLAG_TRYING | LINK_FLAG_HEALTHY | \
                                     LINK_FLAG_ROLLED_BACK | LINK_FLAG_SUP_OK | \
                                     LINK_FLAG_GUARD_OK)

/* 协议状态 -> 状态块字段的 v1 快捷映射（旗标为“或”关系）。 */
#define LINK_RECOVERY_FOR_UPLOADING       LINK_RECOVERY_RECEIVING
#define LINK_RECOVERY_FOR_COMMITTED       LINK_RECOVERY_WRITING
#define LINK_RECOVERY_FOR_PENDING_REBOOT  LINK_RECOVERY_PENDING_REBOOT
#define LINK_RECOVERY_FOR_FAILED          LINK_RECOVERY_FAILED
#define LINK_RECOVERY_FOR_TRYING          LINK_RECOVERY_IDLE
#define LINK_RECOVERY_FOR_HEALTHY         LINK_RECOVERY_IDLE
#define LINK_RECOVERY_FOR_ROLLED_BACK     LINK_RECOVERY_IDLE
#define LINK_FLAGS_FOR_IDLE               UINT32_C(0)
#define LINK_FLAGS_FOR_UPLOADING          UINT32_C(0)
#define LINK_FLAGS_FOR_COMMITTED          UINT32_C(0)
#define LINK_FLAGS_FOR_PENDING_REBOOT     UINT32_C(0)
#define LINK_FLAGS_FOR_TRYING             LINK_FLAG_TRYING
#define LINK_FLAGS_FOR_HEALTHY            LINK_FLAG_HEALTHY
#define LINK_FLAGS_FOR_ROLLED_BACK        LINK_FLAG_ROLLED_BACK
#define LINK_FLAGS_FOR_FAILED             UINT32_C(0)

/* A/B 槽位（slot / pending_slot）。 */
#define LINK_SLOT_A                 UINT32_C(0)
#define LINK_SLOT_B                 UINT32_C(1)
#define LINK_SLOT_UNKNOWN           UINT32_C(0xFFFFFFFF)

/* caps 位：本模块当前真实具备的能力，不是“计划”。 */
#define LINK_CAP_STATUS             UINT32_C(1) /* /dev/chaos_link 状态块 */
#define LINK_CAP_DEV_NODE           UINT32_C(2) /* register_driver 成功 */
#define LINK_CAP_BT                 UINT32_C(4) /* BT 载波已接管 */
#define LINK_CAP_RECOVERY           UINT32_C(8) /* 恢复包协议可用 */
#define LINK_CAP_AB                 UINT32_C(16) /* A/B 槽写入与选择器可用 */

/* 16 字节命令帧（write 路径）。本 spike 只认 magic，命令一律 -ENOSYS。 */
#define LINK_CMD_MAGIC              UINT32_C(0x314B4E4C) /* "LNK1" */
#define LINK_CMD_PING               UINT32_C(0)
#define LINK_CMD_BEGIN              UINT32_C(1)
#define LINK_CMD_WRITE              UINT32_C(2)
#define LINK_CMD_COMMIT             UINT32_C(3)
#define LINK_CMD_APPLY              UINT32_C(4)
#define LINK_CMD_STATUS             UINT32_C(5)
#define LINK_CMD_ABORT              UINT32_C(6)

/* 字段偏移：对外契约。 */
#define LINK_STATUS_OFF_MAGIC          UINT32_C(0x00)
#define LINK_STATUS_OFF_VERSION        UINT32_C(0x04)
#define LINK_STATUS_OFF_STATE          UINT32_C(0x08)
#define LINK_STATUS_OFF_PROTOCOL       UINT32_C(0x0C)
#define LINK_STATUS_OFF_BT_STATE       UINT32_C(0x10)
#define LINK_STATUS_OFF_LAST_ERROR     UINT32_C(0x14)
#define LINK_STATUS_OFF_SLOT           UINT32_C(0x18)
#define LINK_STATUS_OFF_RECOVERY       UINT32_C(0x1C)
#define LINK_STATUS_OFF_UPTIME_MS      UINT32_C(0x20)
#define LINK_STATUS_OFF_CAPS           UINT32_C(0x24)
#define LINK_STATUS_OFF_PENDING_SLOT   UINT32_C(0x28)
#define LINK_STATUS_OFF_RECEIVED_BYTES UINT32_C(0x2C)
#define LINK_STATUS_OFF_EXPECTED_BYTES UINT32_C(0x30)
#define LINK_STATUS_OFF_LAST_CMD       UINT32_C(0x34)
#define LINK_STATUS_OFF_REG_RC         UINT32_C(0x38)
#define LINK_STATUS_OFF_FLAGS          UINT32_C(0x3C)
#define LINK_STATUS_OFF_RESERVED       UINT32_C(0x40)

struct link_status {
    uint32_t magic;          /* 0x00 "CLNK" */
    uint32_t version;        /* 0x04 布局版本 */
    uint32_t state;          /* 0x08 LINK_STATE_* */
    uint32_t protocol;       /* 0x0C 恢复/命令协议版本 */
    uint32_t bt_state;       /* 0x10 LINK_BT_* */
    int32_t  last_error;     /* 0x14 最近错误；0 表示无错误，负数 errno 风格 */
    uint32_t slot;           /* 0x18 当前启动槽；UNKNOWN 表示未接选择器 */
    uint32_t recovery;       /* 0x1C LINK_RECOVERY_* */
    uint32_t uptime_ms;      /* 0x20 模块加载以来的毫秒数；取不到时钟时为 0 */
    uint32_t caps;           /* 0x24 LINK_CAP_* 位或 */
    uint32_t pending_slot;   /* 0x28 待切换槽；UNKNOWN 表示无 */
    uint32_t received_bytes; /* 0x2C 本次恢复已收字节（第一版恒 0） */
    uint32_t expected_bytes; /* 0x30 本次恢复预期字节（第一版恒 0） */
    uint32_t last_cmd;       /* 0x34 最后一条命令号（诊断） */
    int32_t  reg_rc;         /* 0x38 register_driver 返回值；0 = 节点建成 */
    uint32_t flags;          /* 0x3C 保留位；当前恒 0 */
    uint32_t reserved[32];   /* 0x40..0xBF 宿主/安装器不解释 */
};

_Static_assert(sizeof(struct link_status) == LINK_STATUS_SIZE,
               "link_status must stay exactly 192 bytes");
_Static_assert(LINK_STATUS_WORDS == 48u, "link_status is 48 words");
_Static_assert(offsetof(struct link_status, magic) == LINK_STATUS_OFF_MAGIC,
               "magic offset");
_Static_assert(offsetof(struct link_status, version) == LINK_STATUS_OFF_VERSION,
               "version offset");
_Static_assert(offsetof(struct link_status, state) == LINK_STATUS_OFF_STATE,
               "state offset");
_Static_assert(offsetof(struct link_status, protocol) == LINK_STATUS_OFF_PROTOCOL,
               "protocol offset");
_Static_assert(offsetof(struct link_status, bt_state) == LINK_STATUS_OFF_BT_STATE,
               "bt_state offset");
_Static_assert(offsetof(struct link_status, last_error) == LINK_STATUS_OFF_LAST_ERROR,
               "last_error offset");
_Static_assert(offsetof(struct link_status, slot) == LINK_STATUS_OFF_SLOT,
               "slot offset");
_Static_assert(offsetof(struct link_status, recovery) == LINK_STATUS_OFF_RECOVERY,
               "recovery offset");
_Static_assert(offsetof(struct link_status, uptime_ms) == LINK_STATUS_OFF_UPTIME_MS,
               "uptime_ms offset");
_Static_assert(offsetof(struct link_status, caps) == LINK_STATUS_OFF_CAPS,
               "caps offset");
_Static_assert(offsetof(struct link_status, pending_slot) == LINK_STATUS_OFF_PENDING_SLOT,
               "pending_slot offset");
_Static_assert(offsetof(struct link_status, received_bytes) == LINK_STATUS_OFF_RECEIVED_BYTES,
               "received_bytes offset");
_Static_assert(offsetof(struct link_status, expected_bytes) == LINK_STATUS_OFF_EXPECTED_BYTES,
               "expected_bytes offset");
_Static_assert(offsetof(struct link_status, last_cmd) == LINK_STATUS_OFF_LAST_CMD,
               "last_cmd offset");
_Static_assert(offsetof(struct link_status, reg_rc) == LINK_STATUS_OFF_REG_RC,
               "reg_rc offset");
_Static_assert(offsetof(struct link_status, flags) == LINK_STATUS_OFF_FLAGS,
               "flags offset");
_Static_assert(offsetof(struct link_status, reserved) == LINK_STATUS_OFF_RESERVED,
               "reserved offset");

/* 初始化：清零 + 写入 magic/version/协议/槽位/BT 状态。 */
void link_status_init(struct link_status *s, uint32_t slot, uint32_t bt_state,
                      uint32_t protocol);

/* 状态迁移；last_error == 0 表示清空错误。 */
void link_status_set_state(struct link_status *s, uint32_t state, int32_t last_error);
void link_status_set_bt_state(struct link_status *s, uint32_t bt_state,
                              int32_t last_error);
/* 更新 uptime；调用方负责传入单调毫秒。 */
void link_status_set_uptime(struct link_status *s, uint32_t uptime_ms);

/* magic/version 是否匹配。客户端可用它快速判断读到的是不是我们的块。 */
int link_status_is_valid(const struct link_status *s);

#endif /* CHAOS_LINK_STATUS_H */

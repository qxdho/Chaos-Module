/* SPDX-License-Identifier: AGPL-3.0-only
 *
 * 恢复包解析（CRP1，v1）——纯 C、无固件依赖、无 malloc。
 *
 * 权威布局见 docs/RECOVERY-PROTOCOL.md §4：
 *   128 B 包头 + N*80 B 文件表 + payload。
 * 本文件只做“解析 + 校验”，不写盘、不选槽、不碰 BT。
 * 调用方提供完整包缓冲区；解析成功后 payload 指针指向缓冲区内部，
 * 生命周期仍归调用方。
 *
 * 错误码与文档 §7 的 CCN1 status 对齐（低字节直接可放进应答帧）。
 * 无签名 v1：只校验包头 CRC、目标、payload/文件 SHA-256；带签名标志
 * 或 signature_offset/length 非 0 一律 SIGNATURE_UNSUPPORTED。
 */
#ifndef CHAOS_RECOVERY_PKG_H
#define CHAOS_RECOVERY_PKG_H

#include <stdint.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ---- 包头常量（小端） ---- */
#define RECOVERY_PKG_MAGIC          UINT32_C(0x31505243) /* "CRP1" */
#define RECOVERY_PKG_VERSION        UINT32_C(1)
#define RECOVERY_PKG_HEADER_SIZE    UINT32_C(128)
#define RECOVERY_PKG_ENTRY_SIZE     UINT32_C(80)
#define RECOVERY_PKG_MAX_FILES      UINT32_C(16)
#define RECOVERY_PKG_V1_FILES       UINT32_C(2)
#define RECOVERY_PKG_MAX_SIZE       (UINT32_C(8) * UINT32_C(1024) * UINT32_C(1024))
#define RECOVERY_PKG_MAX_PAYLOAD    RECOVERY_PKG_MAX_SIZE

#define RECOVERY_PKG_FLAG_SIGNATURE UINT32_C(0x01)
#define RECOVERY_PKG_FLAG_COMPRESSED UINT32_C(0x02)
#define RECOVERY_PKG_FLAG_AB_REQUIRED UINT32_C(0x04)
#define RECOVERY_PKG_FLAGS_V1       RECOVERY_PKG_FLAG_AB_REQUIRED

/* 包头字符串字段宽度（不含结尾 NUL）。 */
#define RECOVERY_PKG_DEVICE_SIZE    UINT32_C(8)
#define RECOVERY_PKG_FIRMWARE_SIZE  UINT32_C(16)
#define RECOVERY_PKG_TARGET_SIZE    UINT32_C(24)
#define RECOVERY_PKG_PATH_SIZE      UINT32_C(40)
#define RECOVERY_PKG_HASH_SIZE      UINT32_C(32)

#define RECOVERY_PKG_SLOT_A         UINT32_C(0)
#define RECOVERY_PKG_SLOT_B         UINT32_C(1)
#define RECOVERY_PKG_SLOT_AUTO      UINT32_C(0xFF)

#define RECOVERY_PKG_POLICY_EXPLICIT UINT32_C(0)
#define RECOVERY_PKG_POLICY_AUTO     UINT32_C(1)

/* ---- CCN1 恢复 opcode（v1）----
 * 0x70..0x73 是 chaos_files.c 的设置命令，恢复块不得占用。
 * 0x7D..0x7F 保留给签名/多设备，同样不得占用。 */
#define RECOVERY_OP_HELLO           UINT32_C(0x74)
#define RECOVERY_OP_INFO            UINT32_C(0x75)
#define RECOVERY_OP_BEGIN           UINT32_C(0x76)
#define RECOVERY_OP_WRITE           UINT32_C(0x77)
#define RECOVERY_OP_COMMIT          UINT32_C(0x78)
#define RECOVERY_OP_APPLY           UINT32_C(0x79)
#define RECOVERY_OP_ABORT           UINT32_C(0x7A)
#define RECOVERY_OP_REBOOT          UINT32_C(0x7B)
#define RECOVERY_OP_LOG             UINT32_C(0x7C)
#define RECOVERY_OP_RESERVED_FIRST  UINT32_C(0x7D)
#define RECOVERY_OP_RESERVED_LAST   UINT32_C(0x7F)
#define RECOVERY_OP_IS_V1(op) \
    ((uint32_t)(op) >= RECOVERY_OP_HELLO && (uint32_t)(op) <= RECOVERY_OP_LOG)

/* ---- 状态 / 错误码（与文档 §7 一致）---- */
#define RECOVERY_PKG_OK                    0
#define RECOVERY_PKG_ERR_BAD               0x01 /* 参数/格式错误 */
#define RECOVERY_PKG_ERR_IO                0x09
#define RECOVERY_PKG_ERR_UNSUPPORTED       0x0C
#define RECOVERY_PKG_ERR_TOO_LARGE         0x0D
#define RECOVERY_PKG_ERR_BAD_MAGIC         0x20
#define RECOVERY_PKG_ERR_BAD_VERSION       0x21
#define RECOVERY_PKG_ERR_BAD_HEADER        0x22
#define RECOVERY_PKG_ERR_TARGET_MISMATCH   0x23
#define RECOVERY_PKG_ERR_HASH_MISMATCH     0x24
#define RECOVERY_PKG_ERR_SIGNATURE         0x25
#define RECOVERY_PKG_ERR_STATE             0x26
#define RECOVERY_PKG_ERR_RANGE             0x27
#define RECOVERY_PKG_ERR_SLOT              0x28
#define RECOVERY_PKG_ERR_SESSION           0x2B
#define RECOVERY_PKG_ERR_FILE_TABLE        0x2C

/* 期望目标；字符串必须是 NUL 终止的 ASCII。v1 必须提供，不允许跳过目标校验。 */
struct recovery_pkg_target {
    const char *device;    /* 如 "10p" */
    const char *firmware;  /* 如 "3.101.043" */
    const char *target_id; /* 如 "10p-3.101.043" */
};

struct recovery_pkg_file {
    char path[RECOVERY_PKG_PATH_SIZE];
    uint32_t offset; /* 相对 payload 起点 */
    uint32_t length;
    uint8_t sha256[RECOVERY_PKG_HASH_SIZE];
};

struct recovery_pkg {
    uint32_t flags;
    uint32_t payload_offset;
    uint32_t payload_length;
    uint8_t payload_sha256[RECOVERY_PKG_HASH_SIZE];
    uint8_t ab_slot;     /* 0=A, 1=B, 0xFF=自动 */
    uint8_t slot_policy; /* 0=按 ab_slot, 1=自动 */
    uint16_t file_count;
    const uint8_t *payload; /* 指向调用方数据，不拥有 */
    struct recovery_pkg_file files[RECOVERY_PKG_MAX_FILES];
};

/* 解析并完整校验一个 CRP1 v1 包。
 * 返回值：RECOVERY_PKG_OK(0) 或文档 §7 的恢复错误码。
 * 失败时 out 内容未定义；实现内部会先清零。
 * 无 malloc；data 必须保持有效，成功后 out->payload 指向 data 内部。 */
int recovery_pkg_parse(const uint8_t *data, uint32_t len,
                       const struct recovery_pkg_target *expected,
                       struct recovery_pkg *out);

/* 纯 C SHA-256（IEEE，FIPS 180-4），供解析与 host 测试使用。 */
void recovery_pkg_sha256(const uint8_t *data, uint32_t len, uint8_t out[32]);

#ifdef __cplusplus
}
#endif

#endif /* CHAOS_RECOVERY_PKG_H */

/* SPDX-License-Identifier: AGPL-3.0-only
 *
 * 恢复包解析实现（CRP1 v1）。纯 C，无固件符号、无 libc、无 malloc。
 * 布局与校验规则见 docs/RECOVERY-PROTOCOL.md §4。
 */
#include "recovery_pkg.h"

/* ------------------------------------------------------------------ */
/* 小端读取（避免 ARM 非对齐访问）                                      */
/* ------------------------------------------------------------------ */

static uint16_t get_le16(const uint8_t *p)
{
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t get_le32(const uint8_t *p)
{
    return ((uint32_t)p[0]) | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

/* ------------------------------------------------------------------ */
/* CRC32（IEEE 802.3 反射，init/xorout = 0xFFFFFFFF）                  */
/* ------------------------------------------------------------------ */

static uint32_t crc32_byte(uint32_t crc, uint8_t byte)
{
    uint32_t i;

    crc ^= (uint32_t)byte;
    for (i = 0u; i < 8u; ++i) {
        uint32_t mask = 0u - (crc & 1u);
        crc = (crc >> 1) ^ (UINT32_C(0xEDB88320) & mask);
    }
    return crc;
}

/* 对应文档：CRC32(header[0x00..0x0C) + header[0x10..0x80))，
 * header_crc32 字段本身按 0 参与。 */
static uint32_t header_crc32(const uint8_t *header)
{
    uint32_t crc = UINT32_C(0xFFFFFFFF);
    uint32_t i;

    for (i = 0u; i < UINT32_C(0x0C); ++i) {
        crc = crc32_byte(crc, header[i]);
    }
    for (i = 0u; i < 4u; ++i) {
        crc = crc32_byte(crc, 0u);
    }
    for (i = UINT32_C(0x10); i < RECOVERY_PKG_HEADER_SIZE; ++i) {
        crc = crc32_byte(crc, header[i]);
    }
    return crc ^ UINT32_C(0xFFFFFFFF);
}

/* ------------------------------------------------------------------ */
/* SHA-256（FIPS 180-4），32 位状态 + 32 位长度计数，避免 64 位 libcall */
/* ------------------------------------------------------------------ */

struct sha256_ctx {
    uint32_t state[8];
    uint32_t total_lo; /* 已处理字节数低 32 位 */
    uint32_t total_hi; /* 已处理字节数高 32 位 */
    uint8_t block[64];
    uint32_t block_len;
};

static const uint32_t sha256_k[64] = {
    UINT32_C(0x428A2F98), UINT32_C(0x71374491), UINT32_C(0xB5C0FBCF), UINT32_C(0xE9B5DBA5),
    UINT32_C(0x3956C25B), UINT32_C(0x59F111F1), UINT32_C(0x923F82A4), UINT32_C(0xAB1C5ED5),
    UINT32_C(0xD807AA98), UINT32_C(0x12835B01), UINT32_C(0x243185BE), UINT32_C(0x550C7DC3),
    UINT32_C(0x72BE5D74), UINT32_C(0x80DEB1FE), UINT32_C(0x9BDC06A7), UINT32_C(0xC19BF174),
    UINT32_C(0xE49B69C1), UINT32_C(0xEFBE4786), UINT32_C(0x0FC19DC6), UINT32_C(0x240CA1CC),
    UINT32_C(0x2DE92C6F), UINT32_C(0x4A7484AA), UINT32_C(0x5CB0A9DC), UINT32_C(0x76F988DA),
    UINT32_C(0x983E5152), UINT32_C(0xA831C66D), UINT32_C(0xB00327C8), UINT32_C(0xBF597FC7),
    UINT32_C(0xC6E00BF3), UINT32_C(0xD5A79147), UINT32_C(0x06CA6351), UINT32_C(0x14292967),
    UINT32_C(0x27B70A85), UINT32_C(0x2E1B2138), UINT32_C(0x4D2C6DFC), UINT32_C(0x53380D13),
    UINT32_C(0x650A7354), UINT32_C(0x766A0ABB), UINT32_C(0x81C2C92E), UINT32_C(0x92722C85),
    UINT32_C(0xA2BFE8A1), UINT32_C(0xA81A664B), UINT32_C(0xC24B8B70), UINT32_C(0xC76C51A3),
    UINT32_C(0xD192E819), UINT32_C(0xD6990624), UINT32_C(0xF40E3585), UINT32_C(0x106AA070),
    UINT32_C(0x19A4C116), UINT32_C(0x1E376C08), UINT32_C(0x2748774C), UINT32_C(0x34B0BCB5),
    UINT32_C(0x391C0CB3), UINT32_C(0x4ED8AA4A), UINT32_C(0x5B9CCA4F), UINT32_C(0x682E6FF3),
    UINT32_C(0x748F82EE), UINT32_C(0x78A5636F), UINT32_C(0x84C87814), UINT32_C(0x8CC70208),
    UINT32_C(0x90BEFFFA), UINT32_C(0xA4506CEB), UINT32_C(0xBEF9A3F7), UINT32_C(0xC67178F2)
};

static uint32_t rotr32(uint32_t value, uint32_t bits)
{
    return (value >> bits) | (value << (32u - bits));
}

static uint32_t load_be32(const uint8_t *p)
{
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static void store_be32(uint8_t *p, uint32_t value)
{
    p[0] = (uint8_t)(value >> 24);
    p[1] = (uint8_t)(value >> 16);
    p[2] = (uint8_t)(value >> 8);
    p[3] = (uint8_t)value;
}

static void sha256_init(struct sha256_ctx *ctx)
{
    ctx->state[0] = UINT32_C(0x6A09E667);
    ctx->state[1] = UINT32_C(0xBB67AE85);
    ctx->state[2] = UINT32_C(0x3C6EF372);
    ctx->state[3] = UINT32_C(0xA54FF53A);
    ctx->state[4] = UINT32_C(0x510E527F);
    ctx->state[5] = UINT32_C(0x9B05688C);
    ctx->state[6] = UINT32_C(0x1F83D9AB);
    ctx->state[7] = UINT32_C(0x5BE0CD19);
    ctx->total_lo = 0u;
    ctx->total_hi = 0u;
    ctx->block_len = 0u;
}

static void sha256_block(struct sha256_ctx *ctx, const uint8_t *block)
{
    uint32_t w[64];
    uint32_t a, b, c, d, e, f, g, h;
    uint32_t i;

    for (i = 0u; i < 16u; ++i) {
        w[i] = load_be32(block + (i * 4u));
    }
    for (i = 16u; i < 64u; ++i) {
        uint32_t s0 = rotr32(w[i - 15u], 7u) ^ rotr32(w[i - 15u], 18u) ^ (w[i - 15u] >> 3);
        uint32_t s1 = rotr32(w[i - 2u], 17u) ^ rotr32(w[i - 2u], 19u) ^ (w[i - 2u] >> 10);
        w[i] = w[i - 16u] + s0 + w[i - 7u] + s1;
    }

    a = ctx->state[0];
    b = ctx->state[1];
    c = ctx->state[2];
    d = ctx->state[3];
    e = ctx->state[4];
    f = ctx->state[5];
    g = ctx->state[6];
    h = ctx->state[7];

    for (i = 0u; i < 64u; ++i) {
        uint32_t s1 = rotr32(e, 6u) ^ rotr32(e, 11u) ^ rotr32(e, 25u);
        uint32_t ch = (e & f) ^ ((~e) & g);
        uint32_t t1 = h + s1 + ch + sha256_k[i] + w[i];
        uint32_t s0 = rotr32(a, 2u) ^ rotr32(a, 13u) ^ rotr32(a, 22u);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        uint32_t t2 = s0 + maj;

        h = g;
        g = f;
        f = e;
        e = d + t1;
        d = c;
        c = b;
        b = a;
        a = t1 + t2;
    }

    ctx->state[0] += a;
    ctx->state[1] += b;
    ctx->state[2] += c;
    ctx->state[3] += d;
    ctx->state[4] += e;
    ctx->state[5] += f;
    ctx->state[6] += g;
    ctx->state[7] += h;
}

static void sha256_compress_pending(struct sha256_ctx *ctx)
{
    sha256_block(ctx, ctx->block);
    ctx->block_len = 0u;
}

static void sha256_update(struct sha256_ctx *ctx, const uint8_t *data, uint32_t len)
{
    uint32_t old_lo = ctx->total_lo;
    uint32_t i = 0u;

    ctx->total_lo += len;
    if (ctx->total_lo < old_lo) {
        ctx->total_hi += 1u;
    }

    while (i < len) {
        uint32_t space = 64u - ctx->block_len;
        uint32_t take = (len - i < space) ? (len - i) : space;

        {
            uint32_t j;
            for (j = 0u; j < take; ++j) {
                ctx->block[ctx->block_len + j] = data[i + j];
            }
        }
        ctx->block_len += take;
        i += take;
        if (ctx->block_len == 64u) {
            sha256_compress_pending(ctx);
        }
    }
}

static void sha256_final(struct sha256_ctx *ctx, uint8_t out[32])
{
    uint32_t bits_lo = ctx->total_lo << 3;
    uint32_t bits_hi = (ctx->total_hi << 3) | (ctx->total_lo >> 29);
    uint32_t i;

    ctx->block[ctx->block_len++] = 0x80u;
    if (ctx->block_len > 56u) {
        while (ctx->block_len < 64u) {
            ctx->block[ctx->block_len++] = 0u;
        }
        sha256_compress_pending(ctx);
    }
    while (ctx->block_len < 56u) {
        ctx->block[ctx->block_len++] = 0u;
    }

    store_be32(ctx->block + 56u, bits_hi);
    store_be32(ctx->block + 60u, bits_lo);
    sha256_block(ctx, ctx->block);
    ctx->block_len = 0u;

    for (i = 0u; i < 8u; ++i) {
        store_be32(out + (i * 4u), ctx->state[i]);
    }
}

void recovery_pkg_sha256(const uint8_t *data, uint32_t len, uint8_t out[32])
{
    struct sha256_ctx ctx;

    sha256_init(&ctx);
    if (data != NULL && len != 0u) {
        sha256_update(&ctx, data, len);
    }
    sha256_final(&ctx, out);
}

/* ------------------------------------------------------------------ */
/* 基础工具                                                           */
/* ------------------------------------------------------------------ */

static void mem_zero(void *dst, uint32_t n)
{
    uint8_t *p = (uint8_t *)dst;
    uint32_t i;

    for (i = 0u; i < n; ++i) {
        p[i] = 0u;
    }
}

static int bytes_equal(const uint8_t *a, const uint8_t *b, uint32_t n)
{
    uint32_t i;

    for (i = 0u; i < n; ++i) {
        if (a[i] != b[i]) {
            return 0;
        }
    }
    return 1;
}

static int bytes_all_zero(const uint8_t *p, uint32_t n)
{
    uint32_t i;

    for (i = 0u; i < n; ++i) {
        if (p[i] != 0u) {
            return 0;
        }
    }
    return 1;
}

static int str_equal(const char *a, const char *b)
{
    uint32_t i = 0u;

    while (a[i] != '\0' && b[i] != '\0') {
        if (a[i] != b[i]) {
            return 0;
        }
        ++i;
    }
    return a[i] == '\0' && b[i] == '\0';
}

/* 读取定宽 ASCII 字段：必须在本字段内出现 NUL，且只允许可打印 ASCII。
 * dst_size 必须 >= width（保证能放下 NUL）。 */
static int read_ascii_field(const uint8_t *src, uint32_t width, char *dst,
                            uint32_t dst_size, uint32_t *out_len)
{
    uint32_t nul = width;
    uint32_t i;

    if (dst_size < width) {
        return 0;
    }
    for (i = 0u; i < width; ++i) {
        if (src[i] == 0u) {
            nul = i;
            break;
        }
        if (src[i] < 0x20u || src[i] > 0x7Eu) {
            return 0;
        }
        dst[i] = (char)src[i];
    }
    if (nul == width) {
        return 0;
    }
    dst[nul] = '\0';
    for (i = nul + 1u; i < width; ++i) {
        dst[i] = '\0';
    }
    if (out_len != NULL) {
        *out_len = nul;
    }
    return 1;
}

/* v1 路径规则：非空、相对路径、无反斜杠、无 ".." 段、无空段。 */
static int path_is_safe(const char *path, uint32_t len)
{
    uint32_t i;

    if (len == 0u || path[0] == '/') {
        return 0;
    }
    for (i = 0u; i < len; ++i) {
        if (path[i] == '\\') {
            return 0;
        }
        if (path[i] == '/' && (i == 0u || path[i - 1u] == '/')) {
            return 0;
        }
        if (i + 1u < len && path[i] == '.' && path[i + 1u] == '.') {
            int at_start = (i == 0u) || (path[i - 1u] == '/');
            int at_end = (i + 2u == len) || (path[i + 2u] == '/');
            if (at_start && at_end) {
                return 0;
            }
        }
    }
    if (path[len - 1u] == '/') {
        return 0;
    }
    return 1;
}

/* v1 只允许 chaos_link.ko / sup.ko，且按此顺序（字典序）。 */
static int path_is_v1_allowlisted(const char *path, uint32_t index)
{
    if (index == 0u) {
        return str_equal(path, "chaos_link.ko");
    }
    if (index == 1u) {
        return str_equal(path, "sup.ko");
    }
    return 0;
}

/* ------------------------------------------------------------------ */
/* 解析主流程                                                         */
/* ------------------------------------------------------------------ */

int recovery_pkg_parse(const uint8_t *data, uint32_t len,
                       const struct recovery_pkg_target *expected,
                       struct recovery_pkg *out)
{
    uint32_t version, header_size, stored_crc, flags;
    uint32_t signature_offset, signature_length;
    uint32_t payload_offset, payload_length;
    uint32_t table_offset, table_count, entry_size, total_size, reserved;
    uint32_t table_end;
    uint32_t i;
    char device[RECOVERY_PKG_DEVICE_SIZE];
    char firmware[RECOVERY_PKG_FIRMWARE_SIZE];
    char target_id[RECOVERY_PKG_TARGET_SIZE];
    uint8_t digest[RECOVERY_PKG_HASH_SIZE];

    if (data == NULL || out == NULL || expected == NULL) {
        return RECOVERY_PKG_ERR_BAD;
    }
    if (expected->device == NULL || expected->firmware == NULL ||
        expected->target_id == NULL) {
        return RECOVERY_PKG_ERR_BAD;
    }
    mem_zero(out, (uint32_t)sizeof(*out));

    /* 长度 → magic → version/header_size → CRC（文档 §4.2 顺序）。 */
    if (len < RECOVERY_PKG_HEADER_SIZE) {
        return RECOVERY_PKG_ERR_BAD_HEADER;
    }
    if (get_le32(data + 0u) != RECOVERY_PKG_MAGIC) {
        return RECOVERY_PKG_ERR_BAD_MAGIC;
    }
    version = (uint32_t)get_le16(data + 0x04u);
    if (version != RECOVERY_PKG_VERSION) {
        return RECOVERY_PKG_ERR_BAD_VERSION;
    }
    header_size = (uint32_t)get_le16(data + 0x06u);
    if (header_size != RECOVERY_PKG_HEADER_SIZE) {
        return RECOVERY_PKG_ERR_BAD_HEADER;
    }
    stored_crc = get_le32(data + 0x0Cu);
    if (stored_crc != header_crc32(data)) {
        return RECOVERY_PKG_ERR_BAD_HEADER;
    }

    /* 签名：v1 不允许任何签名标志或签名块。 */
    flags = get_le32(data + 0x08u);
    signature_offset = get_le32(data + 0x68u);
    signature_length = (uint32_t)get_le16(data + 0x6Cu);
    if ((flags & RECOVERY_PKG_FLAG_SIGNATURE) != 0u ||
        signature_offset != 0u || signature_length != 0u) {
        return RECOVERY_PKG_ERR_SIGNATURE;
    }
    if ((flags & RECOVERY_PKG_FLAG_COMPRESSED) != 0u) {
        return RECOVERY_PKG_ERR_BAD_HEADER;
    }
    if ((flags & RECOVERY_PKG_FLAGS_V1) == 0u ||
        (flags & ~RECOVERY_PKG_FLAGS_V1) != 0u) {
        return RECOVERY_PKG_ERR_BAD_HEADER;
    }

    if (!read_ascii_field(data + 0x10u, RECOVERY_PKG_DEVICE_SIZE,
                          device, sizeof(device), NULL) ||
        !read_ascii_field(data + 0x18u, RECOVERY_PKG_FIRMWARE_SIZE,
                          firmware, sizeof(firmware), NULL) ||
        !read_ascii_field(data + 0x28u, RECOVERY_PKG_TARGET_SIZE,
                          target_id, sizeof(target_id), NULL)) {
        return RECOVERY_PKG_ERR_BAD_HEADER;
    }

    if (!str_equal(device, expected->device) ||
        !str_equal(firmware, expected->firmware) ||
        !str_equal(target_id, expected->target_id)) {
        return RECOVERY_PKG_ERR_TARGET_MISMATCH;
    }

    payload_offset = get_le32(data + 0x40u);
    payload_length = get_le32(data + 0x44u);
    table_offset = get_le32(data + 0x70u);
    table_count = (uint32_t)get_le16(data + 0x74u);
    entry_size = (uint32_t)get_le16(data + 0x76u);
    total_size = get_le32(data + 0x78u);
    reserved = get_le32(data + 0x7Cu);

    if (reserved != 0u) {
        return RECOVERY_PKG_ERR_BAD_HEADER;
    }
    if (table_offset != RECOVERY_PKG_HEADER_SIZE ||
        entry_size != RECOVERY_PKG_ENTRY_SIZE) {
        return RECOVERY_PKG_ERR_FILE_TABLE;
    }
    if (table_count < 1u || table_count > RECOVERY_PKG_MAX_FILES) {
        return RECOVERY_PKG_ERR_FILE_TABLE;
    }
    if (table_count != RECOVERY_PKG_V1_FILES) {
        return RECOVERY_PKG_ERR_FILE_TABLE; /* v1 固定两个文件 */
    }

    table_end = RECOVERY_PKG_HEADER_SIZE + table_count * RECOVERY_PKG_ENTRY_SIZE;
    if (payload_offset < table_end || (payload_offset & 3u) != 0u) {
        return RECOVERY_PKG_ERR_RANGE;
    }
    if (payload_length == 0u) {
        return RECOVERY_PKG_ERR_RANGE;
    }
    if (payload_length > RECOVERY_PKG_MAX_PAYLOAD) {
        return RECOVERY_PKG_ERR_TOO_LARGE;
    }
    if (total_size > RECOVERY_PKG_MAX_SIZE) {
        return RECOVERY_PKG_ERR_TOO_LARGE;
    }
    if (payload_offset > total_size ||
        payload_length > total_size - payload_offset) {
        return RECOVERY_PKG_ERR_RANGE;
    }
    /* v1 无签名：total_size 必须正好等于 payload 结束位置。 */
    if (total_size != payload_offset + payload_length) {
        return RECOVERY_PKG_ERR_RANGE;
    }
    if (len != total_size) {
        return RECOVERY_PKG_ERR_RANGE;
    }
    if (bytes_all_zero(data + 0x48u, RECOVERY_PKG_HASH_SIZE)) {
        return RECOVERY_PKG_ERR_BAD_HEADER;
    }

    out->ab_slot = data[0x6Eu];
    out->slot_policy = data[0x6Fu];
    if (!(out->ab_slot == RECOVERY_PKG_SLOT_A ||
          out->ab_slot == RECOVERY_PKG_SLOT_B ||
          out->ab_slot == RECOVERY_PKG_SLOT_AUTO)) {
        return RECOVERY_PKG_ERR_SLOT;
    }
    if (!(out->slot_policy == RECOVERY_PKG_POLICY_EXPLICIT ||
          out->slot_policy == RECOVERY_PKG_POLICY_AUTO)) {
        return RECOVERY_PKG_ERR_BAD_HEADER;
    }

    /* payload：先整体 SHA-256，再逐文件。 */
    recovery_pkg_sha256(data + payload_offset, payload_length, digest);
    if (!bytes_equal(digest, data + 0x48u, RECOVERY_PKG_HASH_SIZE)) {
        return RECOVERY_PKG_ERR_HASH_MISMATCH;
    }

    out->flags = flags;
    out->payload_offset = payload_offset;
    out->payload_length = payload_length;
    out->payload = data + payload_offset;
    out->file_count = (uint16_t)table_count;
    for (i = 0u; i < RECOVERY_PKG_HASH_SIZE; ++i) {
        out->payload_sha256[i] = data[0x48u + i];
    }

    for (i = 0u; i < table_count; ++i) {
        const uint8_t *entry = data + table_offset + (i * RECOVERY_PKG_ENTRY_SIZE);
        struct recovery_pkg_file *file = &out->files[i];
        uint32_t path_len = 0u;
        uint32_t file_offset;
        uint32_t file_length;
        uint32_t j;

        if (!read_ascii_field(entry + 0x00u, RECOVERY_PKG_PATH_SIZE,
                              file->path, sizeof(file->path), &path_len)) {
            return RECOVERY_PKG_ERR_FILE_TABLE;
        }
        if (!path_is_safe(file->path, path_len) ||
            !path_is_v1_allowlisted(file->path, i)) {
            return RECOVERY_PKG_ERR_FILE_TABLE;
        }

        file_offset = get_le32(entry + 0x28u);
        file_length = get_le32(entry + 0x2Cu);
        if (file_length == 0u) {
            return RECOVERY_PKG_ERR_FILE_TABLE;
        }
        if (file_offset > payload_length ||
            file_length > payload_length - file_offset) {
            return RECOVERY_PKG_ERR_RANGE;
        }
        if (bytes_all_zero(entry + 0x30u, RECOVERY_PKG_HASH_SIZE)) {
            return RECOVERY_PKG_ERR_HASH_MISMATCH;
        }
        /* v1 只允许两项；重叠检查仍做，避免以后放宽 count 时漏掉。 */
        for (j = 0u; j < i; ++j) {
            uint32_t other_start = out->files[j].offset;
            uint32_t other_end = other_start + out->files[j].length;
            uint32_t this_end = file_offset + file_length;
            if (file_offset < other_end && other_start < this_end) {
                return RECOVERY_PKG_ERR_FILE_TABLE;
            }
        }

        file->offset = file_offset;
        file->length = file_length;
        for (j = 0u; j < RECOVERY_PKG_HASH_SIZE; ++j) {
            file->sha256[j] = entry[0x30u + j];
        }
    }

    for (i = 0u; i < table_count; ++i) {
        recovery_pkg_sha256(out->payload + out->files[i].offset,
                            out->files[i].length, digest);
        if (!bytes_equal(digest, out->files[i].sha256, RECOVERY_PKG_HASH_SIZE)) {
            return RECOVERY_PKG_ERR_HASH_MISMATCH;
        }
    }

    return RECOVERY_PKG_OK;
}

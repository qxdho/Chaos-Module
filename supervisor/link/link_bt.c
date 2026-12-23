/* SPDX-License-Identifier: AGPL-3.0-only
 *
 * chaos_link stage 1 实现：一个独立 NuttX task 里调一次 bt_client_create。
 *
 * 线程模型（关键）：
 *   insmod/ctor 线程只负责 task_spawn；**构造在 worker 自己的任务组里发生**。
 *   构造成功后 worker 不退出，用 usleep 常驻 —— client 在创建时按“当前任务组”
 *   注册了 IPC 接收（docs/BT-PROBE-RESULTS.md §2.1 断言 #4），任务组一消失，
 *   已注册的接收回调就指向死组。所以“造完就退出”比“不造”更危险。
 *
 * 所有权边界（stage 1 刻意如此）：
 *   - client 对象不释放、不注销：构造函数成功路径本来就不释放
 *     （docs/BT-PROBE-RESULTS.md §2.1 断言 #5）；
 *   - worker 常驻到重启：本阶段没有 stop/enable 开关，也没有 rmmod 语义；
 *   - 因此 stage 1 只适合“装一次、重启验证”，不适合长期驻留产品。
 *
 * 为什么可以 spawn：docs/NSH-SPAWN.md:32 明确写了模块可以用已核对的
 * task_spawn 链启动自己的驻留 worker；同一套 ABI 已被 supervisor 的
 * chaos.connect / chaos.capture 等 worker 使用（supervisor/src/connect_radio.rs:21-29）。
 * 证据等级仍是 L2（host 仿真+静态），**不是真机验证**。
 */
#include "link_bt.h"

#if LINK_BT_STAGE < 1
#error "link_bt.c is the stage-1 unit; compile it only with LINK_BT_STAGE>=1"
#endif

#include "bt_addresses.h"

typedef void *(*bt_client_create_fn)(void);
typedef void *(*bt_spp_register_fn)(void *adapter, const uint32_t *callbacks);
typedef uint32_t (*bt_adapter_register_fn)(void *adapter,
                                           const uint32_t *callbacks);
typedef int (*bt_spp_start_fn)(void *adapter, void *app, uint16_t scn,
                               const void *uuid, uint8_t maxconn);
typedef int (*link_task_entry_fn)(int argc, char **argv);
typedef int (*task_spawn_fn)(const char *name, link_task_entry_fn entry,
                             void *actions, void *attr,
                             char **argv, char **envp);
typedef int (*attr_init_fn)(void *attr);
typedef int (*attr_flags_fn)(void *attr, uint32_t flags);
typedef int (*attr_priority_fn)(void *attr, const uint32_t *priority);
typedef int (*attr_stack_fn)(void *attr, uint32_t bytes);
typedef int (*attr_destroy_fn)(void *attr);
typedef int (*usleep_fn)(uint32_t usec);

/* 043 的 modlib 加载器要求 .data 里有一个非零锚点（见 link.c 的 g_data_anchor）；
 * 本单元单独编成 .o 时也带一个，避免只编 BT 时的形状差异。 */
__attribute__((used, section(".data"))) static volatile uint32_t g_bt_anchor = 1u;

/* worker 侧状态。跨任务读，保持 volatile；读侧只做拷贝。 */
static void *volatile g_bt_client;
static void *volatile g_bt_app;
static volatile uint32_t g_bt_state = LINK_BT_DOWN;
static volatile int32_t g_bt_last_error;
static volatile uint32_t g_bt_client_nonnull;
static volatile int32_t g_bt_spawn_pid;
static volatile uint32_t g_bt_started;
static volatile uint32_t g_bt_spp_registered;
static volatile uint32_t g_bt_gap_registered;
static volatile uint32_t g_bt_server_started;
static volatile int32_t g_bt_server_rc;
static volatile int32_t g_bt_peer_state = -1;

static void *link_bt_client_create(void)
{
    bt_client_create_fn create =
        (bt_client_create_fn)(uintptr_t)LINK_BT_CLIENT_CREATE;
    return create();
}

#if LINK_BT_STAGE >= 3
/* ---------------------------------------------------------------- stage 3
 * SPP pipe + 最小 CCN1。只实现 HELLO / GET_ACCESS / PING / 0x31 echo；
 * 文件、恢复包、A/B 一律 UNSUPPORTED。目的是让 App 能完成握手并看到 Link，
 * 不是让 App 以为文件功能可用。
 */
#define LINK_CC_HEADER 16u
#define LINK_CC_VERSION 1u
#define LINK_CC_MAX_WIRE 2304u
#define LINK_CC_MAX_PAYLOAD (LINK_CC_MAX_WIRE - LINK_CC_HEADER)

typedef void *(*link_pipe_open_fn)(void *loop, const char *path,
                                   void *ready_cb, void *cookie);
typedef int (*link_pipe_read_fn)(void *pipe, uint16_t max,
                                 void *read_cb, void *arg);
typedef int (*link_pipe_write_fn)(void *pipe, void *buf, uint32_t len,
                                  void *done_cb);
typedef void (*link_pipe_close_fn)(void *pipe);

static void *volatile g_bt_pipe;
static volatile uint32_t g_bt_pipe_ready;
static volatile uint32_t g_bt_pipe_error;
static volatile uint32_t g_bt_last_op;
static volatile uint32_t g_bt_tx_busy;
static uint8_t g_bt_tx[LINK_CC_MAX_WIRE + 4u];
static uint8_t g_bt_rx[LINK_CC_MAX_WIRE + 4u];
static uint32_t g_bt_rx_used;
static uint32_t g_bt_rx_need;

static uint32_t link_crc32(uint32_t crc, const uint8_t *p, uint32_t n)
{
    uint32_t i, j;
    for (i = 0u; i < n; ++i) {
        crc ^= p[i];
        for (j = 0u; j < 8u; ++j) {
            crc = (crc >> 1) ^ (UINT32_C(0xEDB88320) & (0u - (crc & 1u)));
        }
    }
    return crc;
}

static void link_put16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static uint16_t link_get16(const uint8_t *p)
{
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static void link_put32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

static uint32_t link_get32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint32_t link_encode(uint8_t *out, uint32_t cap, uint8_t op,
                            uint8_t status, uint16_t req,
                            const uint8_t *data, uint32_t len)
{
    uint32_t crc;
    uint32_t i;
    if (cap < LINK_CC_HEADER + len || len > LINK_CC_MAX_PAYLOAD) {
        return 0u;
    }
    out[0] = 'C';
    out[1] = 'C';
    out[2] = 'N';
    out[3] = '1';
    out[4] = LINK_CC_VERSION;
    out[5] = 0u;
    out[6] = op;
    out[7] = status;
    link_put16(out + 8, req);
    link_put16(out + 10, (uint16_t)len);
    for (i = 0u; i < len; ++i) {
        out[LINK_CC_HEADER + i] = data[i];
    }
    crc = link_crc32(UINT32_C(0xFFFFFFFF), out, 12u);
    crc = link_crc32(crc, out + LINK_CC_HEADER, len) ^ UINT32_C(0xFFFFFFFF);
    link_put32(out + 12, crc);
    return LINK_CC_HEADER + len;
}

static void link_pipe_written(void *pipe, void *data, int status)
{
    (void)data;
    if (pipe == g_bt_pipe) {
        g_bt_tx_busy = 0u;
        if (status != 0) {
            g_bt_pipe_error = (uint32_t)(-status);
        }
    }
}

static int link_pipe_send(uint8_t op, uint8_t status, uint16_t req,
                          const uint8_t *payload, uint32_t len)
{
    link_pipe_write_fn write_fn =
        (link_pipe_write_fn)(uintptr_t)LINK_BT_PIPE_WRITE;
    uint32_t n;
    int rc;
    if (g_bt_pipe == 0 || !g_bt_pipe_ready) {
        return -1;
    }
    if (g_bt_tx_busy) {
        return -11;
    }
    n = link_encode(g_bt_tx + 4u, sizeof(g_bt_tx) - 4u, op, status, req,
                    payload, len);
    if (n == 0u) {
        return -22;
    }
    link_put32(g_bt_tx, n);
    g_bt_tx_busy = 1u;
    rc = write_fn(g_bt_pipe, g_bt_tx, n + 4u, (void *)link_pipe_written);
    if (rc != 0) {
        g_bt_tx_busy = 0u;
        g_bt_pipe_error = (uint32_t)(rc < 0 ? -rc : rc);
    }
    return rc;
}

static void link_handle_frame(const uint8_t *p, uint32_t n)
{
    uint8_t out[32];
    uint32_t len;
    uint32_t crc;
    uint8_t op;
    uint16_t req;
    if (n < LINK_CC_HEADER || p[0] != 'C' || p[1] != 'C' ||
        p[2] != 'N' || p[3] != '1' || p[4] != LINK_CC_VERSION) {
        g_bt_pipe_error = 1u;
        return;
    }
    len = link_get16(p + 10);
    if (len > LINK_CC_MAX_PAYLOAD || n != LINK_CC_HEADER + len) {
        g_bt_pipe_error = 2u;
        return;
    }
    crc = link_crc32(UINT32_C(0xFFFFFFFF), p, 12u);
    crc = link_crc32(crc, p + LINK_CC_HEADER, len) ^ UINT32_C(0xFFFFFFFF);
    if (crc != link_get32(p + 12)) {
        g_bt_pipe_error = 3u;
        return;
    }
    op = p[6];
    req = link_get16(p + 8);
    g_bt_last_op = op;

    if (op == 0x01u) { /* HELLO */
        out[0] = LINK_CC_VERSION;
        link_put16(out + 1, 2048u);
        out[3] = 0x10u; /* Android 载波；不声明文件/插件能力 */
        out[4] = 0u;
        link_put16(out + 5, 255u);
        link_put32(out + 7, 8u);
        out[11] = 0u;
        (void)link_pipe_send(0x01u, 0u, req, out, 12u);
        return;
    }
    if (op == 0x42u) { /* GET_ACCESS: 只读，明确未授权写入 */
        out[0] = 1u;
        out[1] = 1u; /* android */
        out[2] = 0u; /* policy allow */
        out[3] = 2u; /* auth state */
        link_put32(out + 4, 1u); /* read only */
        link_put32(out + 8, 0u);
        out[12] = 1u;
        (void)link_pipe_send(0x42u, 0u, req, out, 13u);
        return;
    }
    if (op == 0x30u) { /* PING */
        out[0] = 1u;
        out[1] = 0u;
        out[2] = 0u;
        out[3] = 2u;
        link_put32(out + 4, 0u);
        (void)link_pipe_send(0x30u, 0u, req, out, 8u);
        return;
    }
    if (op == 0x31u) { /* echo benchmark */
        (void)link_pipe_send(0x31u, 0u, req, p + LINK_CC_HEADER, len);
        return;
    }
    /* 其余 op（文件/恢复/终端/设置）本阶段明确拒绝，不假装支持。 */
    (void)link_pipe_send(op, 12u, req, 0, 0u);
}

static void link_pipe_read(void *pipe, const uint8_t *bytes, int32_t count)
{
    uint32_t i;
    if (pipe != g_bt_pipe) {
        return;
    }
    if (count <= 0) {
        g_bt_pipe_error = 4u;
        g_bt_pipe_ready = 0u;
        return;
    }
    for (i = 0u; i < (uint32_t)count; ++i) {
        if (g_bt_rx_used >= sizeof(g_bt_rx)) {
            g_bt_pipe_error = 5u;
            g_bt_rx_used = 0u;
            g_bt_rx_need = 0u;
            return;
        }
        g_bt_rx[g_bt_rx_used++] = bytes[i];
        if (!g_bt_rx_need && g_bt_rx_used >= 4u) {
            uint32_t n = link_get32(g_bt_rx);
            if (n < LINK_CC_HEADER || n > LINK_CC_MAX_WIRE) {
                g_bt_pipe_error = 6u;
                g_bt_rx_used = 0u;
                return;
            }
            g_bt_rx_need = n;
        }
        if (g_bt_rx_need && g_bt_rx_used == g_bt_rx_need + 4u) {
            link_handle_frame(g_bt_rx + 4u, g_bt_rx_need);
            g_bt_rx_used = 0u;
            g_bt_rx_need = 0u;
        }
    }
}

static void link_pipe_ready_cb(void *pipe, int status, void *cookie)
{
    link_pipe_read_fn read_fn =
        (link_pipe_read_fn)(uintptr_t)LINK_BT_PIPE_READ_START;
    (void)cookie;
    if (pipe != g_bt_pipe) {
        return;
    }
    if (status != 0) {
        g_bt_pipe_error = (uint32_t)(status < 0 ? -status : status);
        return;
    }
    if (read_fn(pipe, (uint16_t)LINK_CC_MAX_WIRE,
                (void *)link_pipe_read, 0) != 0) {
        g_bt_pipe_error = 7u;
        return;
    }
    g_bt_pipe_ready = 1u;
    g_bt_pipe_error = 0u;
}

static void link_pipe_open(const char *path)
{
    link_pipe_open_fn open_fn =
        (link_pipe_open_fn)(uintptr_t)LINK_BT_PIPE_OPEN;
    void *loop = *(void *volatile *)(uintptr_t)LINK_BT_LOOP_ADDR;
    if (loop == 0 || path == 0 || path[0] == 0 || g_bt_pipe != 0) {
        return;
    }
    g_bt_pipe = open_fn(loop, path, (void *)link_pipe_ready_cb, 0);
    if (g_bt_pipe == 0) {
        g_bt_pipe_error = 8u;
    }
}
#endif /* LINK_BT_STAGE >= 3 */

/* 负 errno 归一：task_spawn 直接返回负值；posix_spawnattr_* 返回正值。 */
static int32_t link_bt_abs_errno(int rc)
{
    return (rc < 0) ? (int32_t)rc : -(int32_t)rc;
}

/* stage2 的 SPP 回调只记录状态，不 open pipe、不收发数据。
 * 回调运行在 BT loop；这里只写 volatile 标量，不碰 UI/VFS。 */
static void link_bt_spp_state(void *cookie, const uint8_t *address,
                              uint16_t scn, uint16_t port, int state)
{
    (void)cookie;
    (void)address;
    (void)scn;
    (void)port;
    g_bt_peer_state = state;
#if LINK_BT_STAGE >= 3
    if (state == 0 && g_bt_pipe != 0) {
        link_pipe_close_fn close_fn =
            (link_pipe_close_fn)(uintptr_t)LINK_BT_PIPE_CLOSE;
        void *old = g_bt_pipe;
        g_bt_pipe = 0;
        g_bt_pipe_ready = 0u;
        g_bt_tx_busy = 0u;
        g_bt_rx_used = 0u;
        g_bt_rx_need = 0u;
        close_fn(old);
    }
#endif
}

static void link_bt_spp_proxy(void *cookie, const uint8_t *address, int status,
                              uint16_t port, uint16_t mtu, const char *path)
{
    (void)cookie;
    (void)address;
    (void)port;
    (void)mtu;
#if LINK_BT_STAGE >= 3
    if (status == 0 && path != 0) {
        link_pipe_open(path);
        return;
    }
#endif
    /* 还没有 pipe；只记录最近一次 proxy 结果，避免误以为已经能收包。 */
    g_bt_peer_state = status;
}

/* worker 入口：签名与 supervisor/src/connect_radio.rs 的 worker 一致。 */
static int link_bt_worker(int argc, char **argv)
{
    void *client;

    (void)argc;
    (void)argv;

    client = link_bt_client_create();
    if (client == 0) {
        /* 构造函数分配失败会返回 0，且已自行清理（断言 #5）。 */
        g_bt_client = 0;
        g_bt_client_nonnull = 0u;
        g_bt_last_error = -12; /* -ENOMEM：唯一已知的失败语义 */
        g_bt_state = LINK_BT_FAULT;
        return 0;
    }

    g_bt_client = client;
    g_bt_client_nonnull = 1u;
    g_bt_last_error = 0;
    g_bt_state = LINK_BT_READY;

#if LINK_BT_STAGE >= 2
    {
        bt_spp_register_fn reg =
            (bt_spp_register_fn)(uintptr_t)LINK_BT_SPP_APP_REGISTER;
        bt_adapter_register_fn gap_reg =
            (bt_adapter_register_fn)(uintptr_t)LINK_BT_ADAPTER_REGISTER;
        bt_spp_start_fn start =
            (bt_spp_start_fn)(uintptr_t)LINK_BT_SPP_SERVER_START;
        uint32_t callbacks[4];
        uint32_t gap_callbacks[17];
        uint32_t uuid[5];
        int rc;
        unsigned int i;

        for (i = 0u; i < 4u; ++i) {
            callbacks[i] = 0u;
        }
        callbacks[2] = (uint32_t)(uintptr_t)link_bt_spp_state;
        callbacks[3] = (uint32_t)(uintptr_t)link_bt_spp_proxy;

        g_bt_app = reg(client, callbacks);
        if (g_bt_app == 0) {
            g_bt_last_error = -602;
            g_bt_state = LINK_BT_FAULT;
        } else {
            g_bt_spp_registered = 1u;
            for (i = 0u; i < 17u; ++i) {
                gap_callbacks[i] = 0u;
            }
            /* 先注册 adapter/GAP；现有 android_radio 的 server start 之前
             * 一定有这一步。没有它，server start 可能返回 0，但系统侧
             * 没有 SPP 服务记录，Android RFCOMM 会一直超时。 */
            if (!gap_reg(client, gap_callbacks)) {
                g_bt_last_error = -603;
                g_bt_state = LINK_BT_FAULT;
            } else {
                g_bt_gap_registered = 1u;
                uuid[0] = LINK_BT_SPP_UUID_W0;
                uuid[1] = LINK_BT_SPP_UUID_W1;
                uuid[2] = LINK_BT_SPP_UUID_W2;
                uuid[3] = LINK_BT_SPP_UUID_W3;
                uuid[4] = LINK_BT_SPP_UUID_W4;
                rc = start(client, g_bt_app, (uint16_t)LINK_BT_SPP_SCN,
                           uuid, 1u);
                g_bt_server_rc = rc;
                if (rc != 0) {
                    g_bt_last_error = rc;
                    g_bt_state = LINK_BT_FAULT;
                } else {
                    g_bt_server_started = 1u;
                    g_bt_last_error = 0;
                    g_bt_state = LINK_BT_READY;
                }
            }
        }
    }
#endif

    /* 常驻，不返回：任务组必须活着，见文件头“线程模型”。 */
    for (;;) {
        usleep_fn sleep = (usleep_fn)(uintptr_t)LINK_BT_USLEEP;
        (void)sleep(1000000u);
    }
}

int link_bt_stage1_init(void)
{
    /* 20 字节、4 字节对齐。手工清零而不是 `= {0}`：后者会让 clang 生成
     * __aeabi_memclr4，在零 libc 的模块里就是未定义符号（实测 verify 失败）。
     * 用 volatile 写避免编译器再把循环折叠成 memset。
     * +0x10 的 stackaddr 必须保持 NULL，保证由系统分配任务栈。 */
    uint32_t attr[5];
    volatile uint32_t *attr_words = attr;
    uint32_t priority = LINK_BT_TASK_PRIORITY;
    void *attr_ptr = (void *)attr;
    unsigned int i;
    int rc;

    for (i = 0u; i < 5u; ++i) {
        attr_words[i] = 0u;
    }

    if (g_bt_started != 0u) {
        return 0;
    }
    g_bt_started = 1u;
    g_bt_state = LINK_BT_BINDING;
    g_bt_last_error = 0;

    rc = ((attr_init_fn)(uintptr_t)LINK_BT_ATTR_INIT)(attr_ptr);
    if (rc == 0) {
        rc = ((attr_priority_fn)(uintptr_t)LINK_BT_ATTR_PRIORITY)(attr_ptr, &priority);
    }
    if (rc == 0) {
        rc = ((attr_stack_fn)(uintptr_t)LINK_BT_ATTR_STACK)(attr_ptr, LINK_BT_TASK_STACK);
    }
    if (rc == 0) {
        rc = ((attr_flags_fn)(uintptr_t)LINK_BT_ATTR_FLAGS)(attr_ptr, LINK_BT_TASK_FLAGS);
    }
    if (rc == 0) {
        rc = ((task_spawn_fn)(uintptr_t)LINK_BT_TASK_SPAWN)(
            "chaos.link.bt", link_bt_worker, 0, attr_ptr, 0, 0);
    }

    /* spawn 在返回前已应用完属性；之后销毁本地 attr 容器是安全的
     * （docs/NSH-SPAWN.md:50）。destroy 只返回 0，不改变成败判定。 */
    (void)((attr_destroy_fn)(uintptr_t)LINK_BT_ATTR_DESTROY)(attr_ptr);

    if (rc <= 0) {
        g_bt_state = LINK_BT_FAULT;
        g_bt_last_error = link_bt_abs_errno(rc == 0 ? -5 : rc);
        return g_bt_last_error;
    }

    g_bt_spawn_pid = (int32_t)rc;
    return 0;
}

void link_bt_snapshot(struct link_bt_status *out)
{
    if (out == 0) {
        return;
    }
    out->bt_state = g_bt_state;
    out->last_error = g_bt_last_error;
    out->client_nonnull = g_bt_client_nonnull;
    out->spawn_pid = g_bt_spawn_pid;
    out->spp_registered = g_bt_spp_registered;
    out->server_started = g_bt_server_started;
    out->server_rc = g_bt_server_rc;
    out->peer_state = g_bt_peer_state;
#if LINK_BT_STAGE >= 3
    out->pipe_ready = g_bt_pipe_ready;
    out->pipe_error = g_bt_pipe_error;
    out->last_op = g_bt_last_op;
#else
    out->pipe_ready = 0u;
    out->pipe_error = 0u;
    out->last_op = 0u;
#endif
}


/* SPDX-License-Identifier: AGPL-3.0-only
 *
 * chaos_link 状态块：纯数据逻辑，不调用任何固件符号。
 * 因此可以在 host 上单独编译并用 tools/test_link_status.py 校验布局。
 */
#include "link_status.h"

static void zero_bytes(void *dst, uint32_t n)
{
    uint8_t *d = (uint8_t *)dst;
    uint32_t i;
    for (i = 0; i < n; ++i) {
        d[i] = 0u;
    }
}

void link_status_init(struct link_status *s, uint32_t slot, uint32_t bt_state,
                      uint32_t protocol)
{
    if (!s) {
        return;
    }
    zero_bytes(s, sizeof(*s));
    s->magic = LINK_STATUS_MAGIC;
    s->version = LINK_STATUS_LAYOUT_VERSION;
    s->state = LINK_STATE_OFFLINE;
    s->protocol = protocol;
    s->bt_state = bt_state;
    s->last_error = 0;
    s->slot = slot;
    s->recovery = LINK_RECOVERY_IDLE;
    s->uptime_ms = 0u;
    s->caps = LINK_CAP_STATUS;
    s->pending_slot = LINK_SLOT_UNKNOWN;
    s->received_bytes = 0u;
    s->expected_bytes = 0u;
    s->last_cmd = 0u;
    s->reg_rc = 0;
    s->flags = 0u;
}

void link_status_set_state(struct link_status *s, uint32_t state, int32_t last_error)
{
    if (!s) {
        return;
    }
    s->state = state;
    s->last_error = last_error;
}

void link_status_set_bt_state(struct link_status *s, uint32_t bt_state,
                              int32_t last_error)
{
    if (!s) {
        return;
    }
    s->bt_state = bt_state;
    s->last_error = last_error;
}

void link_status_set_uptime(struct link_status *s, uint32_t uptime_ms)
{
    if (!s) {
        return;
    }
    s->uptime_ms = uptime_ms;
}

int link_status_is_valid(const struct link_status *s)
{
    if (!s) {
        return 0;
    }
    return s->magic == LINK_STATUS_MAGIC &&
           s->version == LINK_STATUS_LAYOUT_VERSION;
}

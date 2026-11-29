/* SPDX-License-Identifier: AGPL-3.0-only */
/* Visual reference: 无源流沙, 小米手环 9 Pro UI. */
#define PLUGIN_PAGE_CALLBACK preview_mount
#include "../native_sdk/module.inc"

typedef u32 (*create_row_fn)(u32, const char *, const char *, u32);
typedef u32 (*align_row_fn)(u32, u32, u32, int, int);
typedef u32 (*size_row_fn)(u32, u32, u32);
typedef void (*style_fn)(u32, u32, u32, u32);
typedef u32 (*add_event_fn)(u32, void (*)(u32), u32, u32);
typedef u32 (*event_data_fn)(u32);

enum { RADIUS = 0x0c, BG_COLOR = 0x1c, BG_OPA = 0x1d };
enum { CARD_WIDTH = 324, CARD_HEIGHT = 112, CARD_RADIUS = 36, CARD_GAP = 8 };
enum { ALIGN_OUT_BOTTOM_MID = 14, EVENT_CLICKED = 7 };
enum { COLOR_CARD = 0x262626, COLOR_SELECTED = 0x0d6eff };
static u32 selected;

static void preview_style(u32 row, u32 color)
{
    style_fn style = (style_fn)CHAOS_SYM_LV_OBJ_SET_LOCAL_STYLE_PROP;
    style(row, BG_COLOR, color, 0);
    style(row, BG_OPA, 255, 0);
    style(row, RADIUS, CARD_RADIUS, 0);
}

static void preview_click(u32 event)
{
    if (g_disabled) return;
    u32 row = ((event_data_fn)CHAOS_SYM_LV_EVENT_GET_USER_DATA)(event);
    if (!row) return;
    selected ^= 1u;
    preview_style(row, selected ? COLOR_SELECTED : COLOR_CARD);
}

u32 preview_mount(u32 content, u32 anchor)
{
    if (g_disabled || !content || !anchor) return 0;
    static const char *const labels[] = {"卡片样式", "点击切换", "设计参考"};
    static const char *const subtitles[] = {"双行圆角列表", "普通与选中状态", "无源流沙"};
    u32 previous = anchor;
    for (u32 i = 0; i < 3; ++i) {
        u32 row = ((create_row_fn)CHAOS_SYM_LVX_LIST_ROW_CREATE)(content, labels[i], subtitles[i], 0);
        if (!row) return previous != anchor;
        ((size_row_fn)CHAOS_SYM_LVX_OBJECT_SET_SIZE)(row, CARD_WIDTH, CARD_HEIGHT);
        preview_style(row, i == 1 && selected ? COLOR_SELECTED : COLOR_CARD);
        ((align_row_fn)CHAOS_SYM_LV_OBJ_ALIGN_TO)(row, previous, ALIGN_OUT_BOTTOM_MID, 0, CARD_GAP);
        if (i == 1) {
            ((add_event_fn)CHAOS_SYM_LV_OBJ_ADD_EVENT_CB)(row, preview_click, EVENT_CLICKED, row);
        }
        previous = row;
    }
    return 1;
}

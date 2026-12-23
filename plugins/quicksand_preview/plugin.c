/* SPDX-License-Identifier: AGPL-3.0-only */
/* Visual reference: 无源流沙, 小米手环 9 Pro UI (336x480). */
#define PLUGIN_PAGE_CALLBACK preview_mount
#include "../native_sdk/module.inc"

typedef u32 (*create_row_fn)(u32, const char *, const char *, u32);
typedef u32 (*align_row_fn)(u32, u32, u32, int, int);
typedef u32 (*size_row_fn)(u32, u32, u32);
typedef void (*style_fn)(u32, u32, u32, u32);
typedef u32 (*add_event_fn)(u32, void (*)(u32), u32, u32);
typedef u32 (*event_data_fn)(u32);
typedef int (*update_row_fn)(u32, u32, const char *, const char *, int, u8);

enum { RADIUS = 0x0c, BG_COLOR = 0x1c, BG_OPA = 0x1d };
enum { W = 320, CARD_H = 78, GAP = 8, SECTION_H = 34, BUTTON_H = 56 };
enum { ALIGN_OUT_BOTTOM_MID = 14, EVENT_CLICKED = 7 };
enum {
    COLOR_BG = 0x000000,
    COLOR_CARD = 0x262626,
    COLOR_CARD_2 = 0x2c2c2c,
    COLOR_BLUE = 0x0d6eff,
};
enum { TRAILING_NONE = 0, TRAILING_CHECKBOX = 2, TRAILING_FORWARD = 3 };

static u8 menu_selected;
static u8 button_selected;
static u32 menu_row;
static const char *menu_label;
static const char *menu_sub;

static void preview_style(u32 row, u32 color, u32 radius)
{
    style_fn style = (style_fn)CHAOS_SYM_LV_OBJ_SET_LOCAL_STYLE_PROP;
    style(row, BG_COLOR, color, 0);
    style(row, BG_OPA, 255, 0);
    style(row, RADIUS, radius, 0);
}

static u32 add_section(u32 content, u32 prev, const char *label)
{
    u32 row = ((create_row_fn)CHAOS_SYM_LVX_LIST_ROW_CREATE)(content, label, 0, TRAILING_NONE);
    if (!row) return prev;
    ((size_row_fn)CHAOS_SYM_LVX_OBJECT_SET_SIZE)(row, W, SECTION_H);
    preview_style(row, COLOR_BG, 0);
    ((align_row_fn)CHAOS_SYM_LV_OBJ_ALIGN_TO)(row, prev, ALIGN_OUT_BOTTOM_MID, 0, GAP);
    return row;
}

static u32 add_card(u32 content, u32 prev, const char *label, const char *sub,
                    u32 color, u32 height, u32 trailing, u8 selected)
{
    u32 row = ((create_row_fn)CHAOS_SYM_LVX_LIST_ROW_CREATE)(content, label, sub, trailing);
    if (!row) return prev;
    ((size_row_fn)CHAOS_SYM_LVX_OBJECT_SET_SIZE)(row, W, height);
    preview_style(row, color, 22);
    if (trailing == TRAILING_CHECKBOX) {
        ((update_row_fn)CHAOS_SYM_LVX_LIST_ITEM_UPDATE)(row, 0, label, sub, 0, selected);
    }
    ((align_row_fn)CHAOS_SYM_LV_OBJ_ALIGN_TO)(row, prev, ALIGN_OUT_BOTTOM_MID, 0, GAP);
    return row;
}

static void menu_click(u32 event)
{
    if (g_disabled) return;
    u32 row = ((event_data_fn)CHAOS_SYM_LV_EVENT_GET_USER_DATA)(event);
    if (!row || row != menu_row) return;
    menu_selected ^= 1u;
    preview_style(row, menu_selected ? COLOR_BLUE : COLOR_CARD, 22);
    ((update_row_fn)CHAOS_SYM_LVX_LIST_ITEM_UPDATE)(
        row, 0, menu_label, menu_sub, 0, menu_selected);
}

static void button_click(u32 event)
{
    if (g_disabled) return;
    u32 row = ((event_data_fn)CHAOS_SYM_LV_EVENT_GET_USER_DATA)(event);
    if (!row) return;
    button_selected ^= 1u;
    preview_style(row, button_selected ? COLOR_CARD_2 : COLOR_BLUE, 22);
}

u32 preview_mount(u32 content, u32 anchor)
{
    if (g_disabled || !content || !anchor) return 0;
    u32 prev = anchor;

    prev = add_section(content, prev, "无源流沙 · 9 Pro UI");
    prev = add_card(content, prev, "标题 1", "描述", COLOR_CARD, CARD_H,
                    TRAILING_FORWARD, 0);
    prev = add_card(content, prev, "标题 2", "描述", COLOR_CARD, CARD_H,
                    TRAILING_FORWARD, 0);
    prev = add_card(content, prev, "标题 3", "描述", COLOR_CARD, CARD_H,
                    TRAILING_FORWARD, 0);

    prev = add_section(content, prev, "功能选单");
    prev = add_card(content, prev, "功能 1", "描述", COLOR_CARD, CARD_H,
                    TRAILING_CHECKBOX, 0);
    menu_label = "功能 2";
    menu_sub = "描述";
    menu_row = add_card(content, prev, menu_label, menu_sub,
                        menu_selected ? COLOR_BLUE : COLOR_CARD, CARD_H,
                        TRAILING_CHECKBOX, menu_selected);
    if (menu_row != prev) {
        ((add_event_fn)CHAOS_SYM_LV_OBJ_ADD_EVENT_CB)(
            menu_row, menu_click, EVENT_CLICKED, menu_row);
    }
    prev = menu_row;
    prev = add_card(content, prev, "功能 3", "描述", COLOR_CARD, CARD_H,
                    TRAILING_CHECKBOX, 0);

    prev = add_section(content, prev, "标准页面");
    prev = add_card(content, prev, "等待客户端连接",
                    "请打开手机端应用程序，准备上传内容", COLOR_CARD, 96,
                    TRAILING_NONE, 0);

    prev = add_section(content, prev, "同步状态");
    prev = add_card(content, prev, "正在同步", "内容 23%", COLOR_CARD, 88,
                    TRAILING_NONE, 0);

    prev = add_section(content, prev, "关于");
    prev = add_card(content, prev, "关于", "程序名 1.0 · UI 无源流沙",
                    COLOR_CARD, 88, TRAILING_NONE, 0);

    prev = add_section(content, prev, "按钮");
    u32 start = add_card(content, prev, "开始", 0,
                         button_selected ? COLOR_CARD_2 : COLOR_BLUE, BUTTON_H,
                         TRAILING_NONE, 0);
    if (start != prev) {
        ((add_event_fn)CHAOS_SYM_LV_OBJ_ADD_EVENT_CB)(start, button_click,
                                                     EVENT_CLICKED, start);
    }
    prev = start;
    prev = add_card(content, prev, "设置", 0, COLOR_CARD, BUTTON_H,
                    TRAILING_NONE, 0);
    return prev != anchor;
}

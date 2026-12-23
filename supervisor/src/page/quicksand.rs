//! 无源流沙 9 Pro「一般列表」1:1 宿主预览页。
//!
//! 坐标/字号/颜色直接取自 `小米手环9Pro.sketch` 的 `一般列表` 画板：
//! 336x480、标题栏 72、卡片 324x112 @ x=6、首卡 y=86、间距 8、圆角 36；
//! 标题 MiSans-Medium 32、描述 MiSans-Medium 28、时间 MiSans-Demibold 24。
use crate::fw_api;
use crate::fw_api::fwaddr::p65_style as ps;
use crate::page::{Geom, Page, PageCtx, PageResult};
use crate::*;

#[path = "quicksand_frames.rs"]
mod quicksand_frames;

/// 一个绝对坐标元素：0=矩形，1=文字。
pub(crate) struct El {
    pub kind: u8,
    pub x: i32,
    pub y: i32,
    pub w: u32,
    pub h: u32,
    pub color: u32,
    pub radius: u32,
    pub size: u32,
    pub weight: u8,
    pub text: &'static str,
}

pub(crate) struct FramePage {
    data: &'static [El],
    title: &'static str,
    /// 本页的页号：句柄表按页登记属主，退场时不能把新页的句柄清掉。
    pid: u32,
}

pub(crate) static PAGE_STANDARD: FramePage = FramePage { data: quicksand_frames::STANDARD, title: "传输详情\0" , pid: Pid::QuicksandStandard as u32 };
pub(crate) static PAGE_MENU: FramePage = FramePage { data: quicksand_frames::MENU, title: "文件操作\0" , pid: Pid::QuicksandMenu as u32 };
pub(crate) static PAGE_ABOUT: FramePage = FramePage { data: quicksand_frames::ABOUT, title: "关于\0" , pid: Pid::QuicksandAbout as u32 };
pub(crate) static PAGE_EMPTY: FramePage = FramePage { data: quicksand_frames::EMPTY, title: "暂无文件\0" , pid: Pid::QuicksandEmpty as u32 };

pub(crate) struct QuicksandPage;
pub(crate) static PAGE: QuicksandPage = QuicksandPage;

const W: u32 = 336;
const H: u32 = 480;
const CARD_W: u32 = 324;
const CARD_H: u32 = 112;
const CARD_X: i32 = 6;
const CARD_RADIUS: u32 = 36;

const BG: u32 = 0x000000;
const CARD: u32 = 0x262626;
const WHITE: u32 = 0xFFFFFF;
const SUB: u32 = 0xA8A8A8;   // 卡片副标题: 设计稿实测 #a8a8a8
const TIME: u32 = 0x999999;  // 顶栏时间: 设计稿实测 #999999

/// 安装器里同一张 `back_b.bin` 的 72x72 BGRA 像素；直接嵌进模块，
/// 不再依赖 `/data` 路径和固件图像解码缓存。
const BACK_BIN: &[u8] = include_bytes!("../../../installer/back_b.bin");
const BACK_PIXELS_BYTES: usize = 72 * 72 * 4;
const MORE_BIN: &[u8] = include_bytes!("../../../installer/more_b.bin");
const INFO_BIN: &[u8] = include_bytes!("../../../installer/info_b.bin");
const SYNC_BIN: &[u8] = include_bytes!("../../../installer/sync_a.bin");
const CHECK_BIN: &[u8] = include_bytes!("../../../installer/check_t.bin");
const FADE_BIN: &[u8] = include_bytes!("../../../installer/header_fade.bin");
const INBOX_BIN: &[u8] = include_bytes!("../../../installer/inbox_a.bin");

#[repr(align(64))]
struct Pixels<const N: usize>([u8; N]);
static mut MORE_PIX: Pixels<{ 72 * 72 * 4 }> = Pixels([0; 72 * 72 * 4]);
static mut INFO_PIX: Pixels<{ 72 * 72 * 4 }> = Pixels([0; 72 * 72 * 4]);
static mut SYNC_PIX: Pixels<{ 72 * 72 * 4 }> = Pixels([0; 72 * 72 * 4]);
static mut CHECK_PIX: Pixels<{ 40 * 40 * 4 }> = Pixels([0; 40 * 40 * 4]);
static mut FADE_PIX: Pixels<{ 336 * 86 * 4 }> = Pixels([0; 336 * 86 * 4]);
static mut INBOX_PIX: Pixels<{ 72 * 72 * 4 }> = Pixels([0; 72 * 72 * 4]);
static mut MORE_DESC: [u32; 7] = [0; 7];
static mut INFO_DESC: [u32; 7] = [0; 7];
static mut SYNC_DESC: [u32; 7] = [0; 7];
static mut CHECK_DESC: [u32; 7] = [0; 7];
static mut FADE_DESC: [u32; 7] = [0; 7];
static mut INBOX_DESC: [u32; 7] = [0; 7];
static mut ICONS: [u32; 8] = [0; 8];
static mut ICON_SCALE: [u32; 8] = [256; 8];
static mut ICON_DOWN: [bool; 8] = [false; 8];
/// 每个图标点下去要去哪页；0 = 纯状态图标(勾/同步), 只回弹不跳页。
static mut ICON_TARGET: [u32; 8] = [0; 8];
static mut HEADERS: [u32; 8] = [0; 8];
static mut HEADER_N: usize = 0;
/// 当前这份句柄表登记的是哪一页的控件。
/// 退场页的对象树是在转场动画结束后才真正释放的，那时新页已经重填过句柄；
/// 不认属主就会把新页的句柄清空 —— 现象就是返回上级后整页点不动。
static mut HANDLE_OWNER: u32 = 0;

unsafe fn remember_header(obj: u32) {
    if obj != 0 && HEADER_N < 8 {
        HEADERS[HEADER_N] = obj;
        HEADER_N += 1;
    }
}

unsafe fn raise_headers(parent: u32) {
    for i in 0..HEADER_N {
        pin(HEADERS[i], parent);
    }
}

unsafe fn icon_index(event: u32) -> usize {
    fw_api::event_user_data(event) as usize
}

unsafe fn icon_set_scale(i: usize) {
    if i >= 8 || ICONS[i] == 0 { return; }
    fw_api::background_image_set_scale(ICONS[i], ICON_SCALE[i], ICON_SCALE[i]);
}

// 按下/松开只切两态，一次调用到位，不跨拍插值 —— 维护节拍空闲时是 200ms，
// 插值必然演成「缩一点、停一下、再缩一点」。
unsafe fn icon_rest(i: usize) {
    if i >= 8 { return; }
    anim_stop(AK_ICON, i as u8);
    ICON_SCALE[i] = 256;
    icon_set_scale(i);
}

unsafe extern "C" fn icon_press(event: u32) {
    let i = icon_index(event);
    if i >= 8 || ICON_DOWN[i] { return; }
    ICON_DOWN[i] = true;
    anim_start(AK_ICON, i as u8, ICON_SCALE[i] as i32, 240);
}

unsafe extern "C" fn icon_release(event: u32) {
    let i = icon_index(event);
    if i >= 8 || !ICON_DOWN[i] { return; }
    ICON_DOWN[i] = false;
    icon_rest(i);
}

unsafe extern "C" fn icon_cancel(event: u32) {
    let i = icon_index(event);
    if i >= 8 { return; }
    ICON_DOWN[i] = false;
    icon_rest(i);
}

unsafe extern "C" fn icon_click(event: u32) {
    let i = icon_index(event);
    if i >= 8 { return; }
    let target = ICON_TARGET[i];
    if target != 0 { crate::ui::nav_goto(target, 0); }
}

unsafe fn icon_descriptor(
    bin: &[u8],
    pixels: &mut [u8],
    desc: &mut [u32; 7],
    w: u32,
    h: u32,
) -> u32 {
    if desc[0] == 0 {
        let bytes = (w * h * 4) as usize;
        pixels[..bytes].copy_from_slice(&bin[12..12 + bytes]);
        *desc = [
            0x1019,
            (h << 16) | w,
            w * 4,
            bytes as u32,
            pixels.as_mut_ptr() as u32,
            0,
            0,
        ];
    }
    desc.as_mut_ptr() as u32
}

unsafe fn pin(obj: u32, parent: u32) {
    if obj != 0 {
        fw_api::obj_add_flag(obj, 0x40000); // LV_OBJ_FLAG_FLOATING
        let n = fw_api::obj_child_count(parent);
        if n > 0 { fw_api::obj_move_to_index(obj, n - 1); }
    }
}

unsafe fn draw_icon(ctx: &PageCtx, desc: u32, x: i32, y: i32, w: u32, h: u32, target: u32) -> u32 {
    let obj = fw_api::background_image_create(ctx.content);
    if obj == 0 { return 0; }
    if y < 86 || (x >= 250 && y >= 390) { pin(obj, ctx.content); remember_header(obj); }
    fw_api::background_image_set_source(obj, desc);
    fw_api::obj_set_size_wh(obj, w, h);
    fw_api::obj_align(obj, fw_api::align::TOP_LEFT, x, y);
    fw_api::background_image_set_pivot(obj, (w / 2) as i32, (h / 2) as i32);
    fw_api::obj_add_flag(obj, fw_api::LV_OBJ_FLAG_CLICKABLE);
    for i in 0..8 {
        if ICONS[i] == 0 {
            ICONS[i] = obj;
            ICON_SCALE[i] = 256;
            ICON_DOWN[i] = false;
            ICON_TARGET[i] = target;
            fw_api::obj_add_event(obj, icon_press as usize as u32, 1, i as u32);
            fw_api::obj_add_event(obj, icon_release as usize as u32, 8, i as u32);
            fw_api::obj_add_event(obj, icon_cancel as usize as u32, 3, i as u32);
            fw_api::obj_add_event(obj, icon_click as usize as u32, 7, i as u32);
            break;
        }
    }
    obj
}

unsafe fn draw_fade(ctx: &PageCtx) {
    let d = icon_descriptor(FADE_BIN, &mut FADE_PIX.0, &mut FADE_DESC, 336, 86);
    let obj = fw_api::background_image_create(ctx.content);
    if obj == 0 { return; }
    fw_api::background_image_set_source(obj, d);
    fw_api::obj_set_size_wh(obj, 336, 86);
    fw_api::obj_align(obj, fw_api::align::TOP_LEFT, 0, 0);
    // 只固定位置，不提前抬到最上层；等内容画完再画，天然盖住卡片。
    fw_api::obj_add_flag(obj, 0x40000);
}

/// 纯图片元素：插图/图标底图，不接点击也没有回弹（不是按钮）。
unsafe fn draw_picture(ctx: &PageCtx, desc: u32, x: i32, y: i32, w: u32, h: u32) -> u32 {
    let obj = fw_api::background_image_create(ctx.content);
    if obj == 0 { return 0; }
    fw_api::background_image_set_source(obj, desc);
    fw_api::obj_set_size_wh(obj, w, h);
    fw_api::obj_align(obj, fw_api::align::TOP_LEFT, x, y);
    obj
}

unsafe fn draw_page_icons(ctx: &PageCtx, title: &str) {
    ICONS = [0; 8];
    ICON_TARGET = [0; 8];
    if title.starts_with("传输详情") {
        let d = icon_descriptor(MORE_BIN, &mut MORE_PIX.0, &mut MORE_DESC, 72, 72);
        let _ = draw_icon(ctx, d, 258, 6, 72, 72, 0);
    } else if title.starts_with("文件操作") {
        let d = icon_descriptor(INFO_BIN, &mut INFO_PIX.0, &mut INFO_DESC, 72, 72);
        let _ = draw_icon(ctx, d, 258, 6, 72, 72, 0);
        let c = icon_descriptor(CHECK_BIN, &mut CHECK_PIX.0, &mut CHECK_DESC, 40, 40);
        let _ = draw_icon(ctx, c, 270, 122, 40, 40, 0);   // 勾是状态图标; 40x40 框按 sketch 原稿 (270,122)
    } else if title.starts_with("暂无文件") {
        let d = icon_descriptor(MORE_BIN, &mut MORE_PIX.0, &mut MORE_DESC, 72, 72);
        let _ = draw_icon(ctx, d, 258, 6, 72, 72, 0);
        let s = icon_descriptor(SYNC_BIN, &mut SYNC_PIX.0, &mut SYNC_DESC, 72, 72);
        let _ = draw_icon(ctx, s, 258, 402, 72, 72, 0);   // 同步是状态, 不是按钮
        // 中间收件箱托盘：原稿是描边图形，矩形拼不出来，直接用设计稿同位置
        // 裁下来的 72x72 像素（底色就是卡片色 #262626，拼上去无缝）。
        let t = icon_descriptor(INBOX_BIN, &mut INBOX_PIX.0, &mut INBOX_DESC, 72, 72);
        let _ = draw_picture(ctx, t, 131, 173, 72, 72);
    }
}

#[repr(align(64))]
struct BackPixels([u8; BACK_PIXELS_BYTES]);
static mut BACK_PIXELS: BackPixels = BackPixels([0; BACK_PIXELS_BYTES]);
static mut BACK_DESC: [u32; 7] = [0; 7];
static mut BACK_OBJ: u32 = 0;
static mut BACK_SCALE: u32 = 256;
static mut BACK_DOWN: bool = false;
static mut CARDS: [u32; 4] = [0; 4];
static mut CARD_DOWN: [bool; 4] = [false; 4];
/// 每张卡的原始几何：按下按这张卡自己的比例缩，松开回自己的尺寸。
/// 不能都用 324x112 —— 关于页那张卡是 324x194，按 112 恢复会当场变矮。
static mut CARD_CUR: [u32; 4] = [CARD_W; 4];
static mut CARD_W0: [u32; 4] = [CARD_W; 4];
static mut CARD_H0: [u32; 4] = [CARD_H; 4];
static mut CARD_X0: [i32; 4] = [CARD_X; 4];
static mut CARD_Y: [i32; 4] = [86; 4];
/// 每张卡点下去要去哪一页；0 = 只回弹、不跳页。
static mut CARD_TARGET: [u32; 4] = [0; 4];

/// 按下时相对原尺寸缩多少像素（宽度方向）。
const CARD_PRESS_DW: u32 = 8;

// ===== 按下动画：单开一条 16ms 帧定时器 =====
//
// 不能用页面 tick 驱动：维护节拍空闲时是 200ms（watchface::tick_adapt 的
// TICK_MID_MS），8px 的收缩拆成两拍就是「缩一点 → 卡住 → 再缩一点」。
// 这里单独一条 timer，只在动画在播时按 16ms 跑（≈60fps），播完把周期放到 60s
// 相当于停用；建句柄前先读回周期验证，验不过就退回即时切换，绝不赌没确认的指针。

const ANIM_MS: u32 = 130;
const ANIM_TICK_MS: u32 = 16;
const ANIM_IDLE_MS: u32 = 60_000;
const ANIM_SCALE: i32 = 1000;

const AK_CARD: u8 = 0;
const AK_ICON: u8 = 1;
const AK_BACK: u8 = 2;

struct Anim {
    kind: u8,
    idx: u8,
    from: i32,
    to: i32,
    t0: u32,
    active: bool,
}

static mut ANIM: Anim = Anim { kind: 0, idx: 0, from: 0, to: 0, t0: 0, active: false };
static mut ANIM_TIMER: u32 = 0;

unsafe fn anim_park() {
    if ANIM_TIMER != 0 { fw_api::timer_set_period(ANIM_TIMER, ANIM_IDLE_MS); }
}

unsafe fn anim_apply(kind: u8, idx: usize, v: i32) {
    let val = if v < 1 { 1 } else { v };
    match kind {
        AK_CARD => {
            if idx >= 4 { return; }
            let w = val as u32;
            let w0 = CARD_W0[idx].max(1);
            card_apply(idx, w, CARD_H0[idx] * w / w0);
        }
        AK_ICON => {
            if idx >= 8 { return; }
            ICON_SCALE[idx] = val as u32;
            icon_set_scale(idx);
        }
        AK_BACK => back_scale(val as u32),
        _ => {}
    }
}

unsafe extern "C" fn anim_timer_cb(_timer: u32) {
    if !ANIM.active {
        anim_park();
        return;
    }
    let dur = if ANIM_MS == 0 { 1 } else { ANIM_MS };
    let el = fw_api::capture_now_ms().wrapping_sub(ANIM.t0);
    let u = if el >= dur { ANIM_SCALE as u32 } else { el * ANIM_SCALE as u32 / dur };
    let inv = ANIM_SCALE as u32 - u;
    // ease-out cubic: 起手快、收尾软（p 用千分比算，避免浮点）
    let p = ANIM_SCALE as u32 - (inv * inv * inv) / 1_000_000;
    let v = ANIM.from + (ANIM.to - ANIM.from) * p as i32 / ANIM_SCALE;
    anim_apply(ANIM.kind, ANIM.idx as usize, v);
    if el >= dur {
        anim_apply(ANIM.kind, ANIM.idx as usize, ANIM.to);
        ANIM.active = false;
        anim_park();
    }
}

/// 建动画定时器。只在 render（UI 线程）里调：事件回调里建 LVGL 定时器没必要冒险。
/// 建完读回周期验证，验不过就永远不做动画（`anim_arm` 里会退化成即时切换）。
unsafe fn anim_ensure() {
    if ANIM_TIMER != 0 { return; }
    let cb: unsafe extern "C" fn(u32) = anim_timer_cb;
    let t = fw_api::timer_create(cb as usize as u32, ANIM_IDLE_MS, 0);
    if t == 0 { return; }
    if fw_api::timer_period_of(t) != ANIM_IDLE_MS { return; }
    ANIM_TIMER = t;
}

unsafe fn anim_arm() {
    if ANIM_TIMER != 0 { fw_api::timer_set_period(ANIM_TIMER, ANIM_TICK_MS); }
}

/// 起一段动画；定时器不可用时退化成即时切换（至少不漏掉反馈）。
unsafe fn anim_start(kind: u8, idx: u8, from: i32, to: i32) {
    if from == to {
        anim_apply(kind, idx as usize, to);
        return;
    }
    ANIM.kind = kind;
    ANIM.idx = idx;
    ANIM.from = from;
    ANIM.to = to;
    ANIM.t0 = fw_api::capture_now_ms();
    ANIM.active = true;
    anim_arm();
    if ANIM_TIMER == 0 {
        ANIM.active = false;
        anim_apply(kind, idx as usize, to);
    }
}

/// 立刻结束 idx 这一项的动画（松手/取消/离树），不留下半截状态。
unsafe fn anim_stop(kind: u8, idx: u8) {
    if ANIM.active && ANIM.kind == kind && ANIM.idx == idx {
        ANIM.active = false;
        anim_park();
    }
}

unsafe fn card_index(event: u32) -> usize {
    fw_api::event_user_data(event) as usize
}

// 按下：130ms 缓出动画缩到按下尺寸（16ms 一拍，约 8 帧）。
// 松开/取消：立刻回原尺寸（点击会马上跳页，回弹段看不到，所以不做）。
unsafe extern "C" fn card_press(event: u32) {
    let i = card_index(event);
    if i >= 4 || CARD_DOWN[i] { return; }
    CARD_DOWN[i] = true;
    let to = CARD_W0[i].saturating_sub(CARD_PRESS_DW).max(1) as i32;
    anim_start(AK_CARD, i as u8, CARD_CUR[i] as i32, to);
}

unsafe fn card_rest(i: usize) {
    if i >= 4 { return; }
    anim_stop(AK_CARD, i as u8);
    CARD_CUR[i] = CARD_W0[i];
    card_apply(i, CARD_W0[i], CARD_H0[i]);
}

unsafe extern "C" fn card_release(event: u32) {
    let i = card_index(event);
    if i >= 4 || !CARD_DOWN[i] { return; }
    CARD_DOWN[i] = false;
    card_rest(i);
}

unsafe extern "C" fn card_cancel(event: u32) {
    let i = card_index(event);
    if i >= 4 { return; }
    CARD_DOWN[i] = false;
    card_rest(i);
}

unsafe extern "C" fn card_click(event: u32) {
    let i = card_index(event);
    if i >= 4 { return; }
    let target = CARD_TARGET[i];
    if target != 0 { crate::ui::nav_goto(target, 0); }
}

unsafe fn back_scale(scale: u32) {
    BACK_SCALE = scale;
    if BACK_OBJ != 0 {
        fw_api::background_image_set_scale(BACK_OBJ, scale, scale);
    }
}

unsafe fn back_rest() {
    anim_stop(AK_BACK, 0);
    back_scale(256);
}

unsafe extern "C" fn back_press(_event: u32) {
    if BACK_DOWN { return; }
    BACK_DOWN = true;
    anim_start(AK_BACK, 0, BACK_SCALE as i32, 246);
}

unsafe extern "C" fn back_click(_event: u32) {
    // CLICKED 只在按下和松手都落在按钮内时由 LVGL 派发；
    // 滑出后松手不会走到这里，因此不会再返回。点击立即返回。
    BACK_DOWN = false;
    BACK_OBJ = 0;
    crate::ui::nav_back();
}

unsafe extern "C" fn back_release(_event: u32) {
    if !BACK_DOWN { return; }
    BACK_DOWN = false;
    back_rest();
}

unsafe extern "C" fn back_cancel(_event: u32) {
    if !BACK_DOWN { return; }
    BACK_DOWN = false;
    back_rest();
}

unsafe fn card_apply(i: usize, w: u32, h: u32) {
    if i >= 4 { return; }
    let card = CARDS[i];
    if card == 0 { return; }
    CARD_CUR[i] = w;
    fw_api::obj_set_size_wh(card, w, h);
    fw_api::obj_align(
        card,
        fw_api::align::TOP_LEFT,
        CARD_X0[i] + ((CARD_W0[i] as i32 - w as i32) / 2),
        CARD_Y[i] + ((CARD_H0[i] as i32 - h as i32) / 2),
    );
}

unsafe fn back_descriptor() -> u32 {
    if BACK_DESC[0] == 0 {
        let start = 12;
        BACK_PIXELS
            .0
            .copy_from_slice(&BACK_BIN[start..start + BACK_PIXELS_BYTES]);
        BACK_DESC = [
            0x1019,
            (72u32 << 16) | 72u32,
            72 * 4,
            BACK_PIXELS_BYTES as u32,
            core::ptr::addr_of!(BACK_PIXELS.0) as u32,
            0,
            0,
        ];
    }
    core::ptr::addr_of!(BACK_DESC) as u32
}

/// 取一张 MiSans face。走 font_apply 的共享台账: `fw_mfont_create_named` 每调一次
/// 就新分配 0x28B + 重开字体文件, 自绘页每帧 render 建几张 = 每次进页漏几张,
/// 攒下去就是"文字变乱/不画"。台账命中即复用, 失败返回 0 由 `text()` 退回系统样式。
unsafe fn face(name: &[u8], size: u32) -> u32 {
    crate::font_apply::shared_face(name.as_ptr(), size)
}

/// 顶栏时间：读系统本地时间(HH:MM)；读不到就保留上一次的值。
static mut TIME_BUF: [u8; 6] = *b"09:28\0";

unsafe fn header_time() -> &'static [u8] {
    if let Some(tm) = crate::time_set::now_tm() {
        let (h, m) = (tm[2], tm[1]);
        if (0..24).contains(&h) && (0..60).contains(&m) {
            TIME_BUF[0] = b'0' + (h / 10) as u8;
            TIME_BUF[1] = b'0' + (h % 10) as u8;
            TIME_BUF[3] = b'0' + (m / 10) as u8;
            TIME_BUF[4] = b'0' + (m % 10) as u8;
        }
    }
    core::slice::from_raw_parts(core::ptr::addr_of!(TIME_BUF) as *const u8, 6)
}

unsafe fn text(
    parent: u32,
    value: &[u8],
    x: i32,
    y: i32,
    w: u32,
    h: u32,
    font: u32,
    color: u32,
    centered: bool,
) -> u32 {
    let obj = fw_api::label_create(parent);
    if obj == 0 {
        return 0;
    }
    fw_api::label_set_long_mode(obj, 4); // CLIP：不折行
    fw_api::obj_set_size_wh(obj, w, h);
    if font != 0 {
        fw_api::obj_set_style_text_font(obj, font, 0);
    } else {
        fw_api::style_apply(obj, crate::FW_STYLE_MISANS_REG_24, 255, 0);
    }
    fw_api::obj_style_color_a70(obj, color, 0);
    if centered {
        // TEXT_ALIGN = 94, CENTER = 2（蓝牙模块与 page.rs 都用这个字面值）
        fw_api::obj_set_local_style_prop(obj, 94, 2, 0);
    }
    fw_api::label_set_text(obj, value.as_ptr());
    fw_api::obj_align(obj, fw_api::align::TOP_LEFT, x, y);
    crate::page::no_scroll(obj);
    obj
}

unsafe fn rect(parent: u32, x: i32, y: i32, w: u32, h: u32, radius: u32, color: u32) -> u32 {
    let obj = fw_api::obj_create(parent, 0);
    if obj == 0 {
        return 0;
    }
    fw_api::obj_clear_box_spacing(obj);
    fw_api::obj_clear_scrollable(obj);
    fw_api::obj_set_size_wh(obj, w, h);
    // 通用 obj 的默认主题是白底；只写 BG_COLOR 不会盖掉它，必须走
    // obj_style_color + background_set_opa（键盘/遮罩页也是这条）。
    fw_api::obj_style_color(obj, color, 0);
    fw_api::background_set_opa(obj, 255);
    fw_api::obj_set_local_style_prop(obj, ps::RADIUS, radius, 0);
    fw_api::obj_align(obj, fw_api::align::TOP_LEFT, x, y);
    crate::page::no_scroll(obj);
    obj
}

/// 卡片滚动层：设计稿的列表是在固定顶栏下滑动的（第 4 张卡只露一截）。
/// 卡片和顶栏共用一个父对象时，滑动会把返回键/时间/标题一起拖走 —— 之前
/// 「内容压住顶栏」的现象就是这么来的。这里给卡片单独一层：层的尺寸正好一屏、
/// 只允许纵向滚动，顶栏（返回/时间/标题/渐变）留在 content，天然不动。
unsafe fn scroll_layer(parent: u32) -> u32 {
    let c = fw_api::obj_create(parent, 0);
    if c == 0 { return parent; }
    fw_api::obj_clear_box_spacing(c);
    fw_api::background_set_opa(c, 0);
    fw_api::obj_set_size_wh(c, W, H);
    fw_api::obj_align(c, fw_api::align::TOP_LEFT, 0, 0);
    fw_api::obj_set_scroll_dir(c, fw_api::LV_DIR_VER);
    fw_api::obj_add_flag(c, fw_api::LV_OBJ_FLAG_SCROLLABLE);
    c
}

/// 页面对象树被固件删掉后必须作废全部句柄：tick/事件再来时拿旧句柄
/// 就是写已释放内存（UAF）。
/// 只在该页确实是当前句柄属主时作废句柄；别的页退场不许动当前页的句柄。
unsafe fn forget_handles(pid: u32) {
    if HANDLE_OWNER != pid { return; }
    HANDLE_OWNER = 0;
    ANIM.active = false;
    anim_park();
    BACK_OBJ = 0;
    BACK_DOWN = false;
    HEADER_N = 0;
    CARDS = [0; 4];
    CARD_DOWN = [false; 4];
    CARD_TARGET = [0; 4];
    ICONS = [0; 8];
    ICON_DOWN = [false; 8];
    ICON_TARGET = [0; 8];
}

impl Page for QuicksandPage {
    fn fill_title(&self, buf: *mut u8) {
        unsafe { put_str(buf, "\0".as_bytes()); }
    }

    fn title_mode(&self) -> u32 { 0 }

    fn geometry(&self) -> Geom { Geom::FullBleed }

    fn render(&self, ctx: &PageCtx) -> PageResult {
        unsafe {
            // 9 Pro 画板没有系统标题栏；宿主仍会建一条 56px 的 title，
            // 不隐藏就会盖住自绘返回键。
            if ctx.title != 0 {
                fw_api::obj_add_flag(ctx.title, 1); // LV_OBJ_FLAG_HIDDEN
                fw_api::obj_set_size_wh(ctx.title, 0, 0);
            }
            HANDLE_OWNER = Pid::Quicksand as u32;
            anim_ensure();
            HEADER_N = 0;
            let _ = rect(ctx.content, 0, 0, W, H, 48, BG);

            let face_m32 = face(b"MiSans-Medium\0", 32);
            let face_m28 = face(b"MiSans-Medium\0", 28);
            let face_d24 = face(b"MiSans-Demibold\0", 24);

            let back = fw_api::background_image_create(ctx.content);
            if back != 0 {
                fw_api::background_image_set_source(back, back_descriptor());
                fw_api::obj_set_size_wh(back, 72, 72);
                fw_api::obj_align(back, fw_api::align::TOP_LEFT, 6, 6);
                fw_api::obj_add_flag(back, fw_api::LV_OBJ_FLAG_CLICKABLE);
                fw_api::background_image_set_pivot(back, 36, 36);
                pin(back, ctx.content);
                remember_header(back);
                BACK_OBJ = back;
                BACK_SCALE = 256;
                BACK_DOWN = false;
                fw_api::obj_add_event(back, back_press as usize as u32, 1, 0);
                fw_api::obj_add_event(back, back_release as usize as u32, 8, 0);
                fw_api::obj_add_event(back, back_cancel as usize as u32, 3, 0);
                fw_api::obj_add_event(back, back_click as usize as u32, 7, 0);
            }

            let time_obj = text(ctx.content, header_time(), 77, 7, 182, 32, face_d24, TIME, true);
            pin(time_obj, ctx.content);
            remember_header(time_obj);
            let title_obj = text(ctx.content, "设备\0".as_bytes(), 77, 35, 182, 42, face_m32, WHITE, true);
            pin(title_obj, ctx.content);
            remember_header(title_obj);

            // 卡片进滚动层，顶栏留在 content：滑列表不动顶栏。
            let layer = scroll_layer(ctx.content);
            let ys = [86i32, 206, 326, 446];
            CARD_TARGET = [
                Pid::QuicksandStandard as u32,
                Pid::QuicksandMenu as u32,
                Pid::QuicksandAbout as u32,
                Pid::QuicksandEmpty as u32,
            ];
            for (i, y) in ys.iter().enumerate() {
                let card = rect(layer, CARD_X, *y, CARD_W, CARD_H, CARD_RADIUS, CARD);
                if card == 0 { continue; }
                let title = match i {
                    0 => "设备文件\0".as_bytes(),
                    1 => "传输记录\0".as_bytes(),
                    2 => "插件管理\0".as_bytes(),
                    _ => "关于 Chaos\0".as_bytes(),
                };
                let sub = match i {
                    0 => "浏览手环存储\0".as_bytes(),
                    1 => "最近的同步任务\0".as_bytes(),
                    2 => "安装与卸载\0".as_bytes(),
                    _ => "版本与作者\0".as_bytes(),
                };
                CARDS[i] = card;
                CARD_Y[i] = *y;
                CARD_DOWN[i] = false;
                CARD_W0[i] = CARD_W;
                CARD_H0[i] = CARD_H;
                CARD_CUR[i] = CARD_W;
                CARD_X0[i] = CARD_X;
                fw_api::obj_add_flag(card, fw_api::LV_OBJ_FLAG_CLICKABLE);
                fw_api::obj_add_event(card, card_press as usize as u32, 1, i as u32);
                fw_api::obj_add_event(card, card_release as usize as u32, 8, i as u32);
                fw_api::obj_add_event(card, card_cancel as usize as u32, 3, i as u32);
                fw_api::obj_add_event(card, card_click as usize as u32, 7, i as u32);
                let _ = text(card, title, 19, 14, 200, 45, face_m32, WHITE, false);
                let _ = text(card, sub, 19, 61, 200, 40, face_m28, SUB, false);
            }
            draw_fade(ctx);
            draw_page_icons(ctx, "一般列表");
            raise_headers(ctx.content);
        }
        Ok(())
    }

    fn on_click(&self, _idx: usize) {}

    fn on_tree_gone(&self) { unsafe { forget_handles(Pid::Quicksand as u32); } }

    fn on_instance_reset(&self) { unsafe { forget_handles(Pid::Quicksand as u32); } }

}

unsafe fn frame_face(size: u32, weight: u8) -> u32 {
    let name: &[u8] = if weight != 0 {
        b"MiSans-Demibold\0"
    } else {
        b"MiSans-Medium\0"
    };
    face(name, size)
}

unsafe fn render_frame(ctx: &PageCtx, data: &[El], title: &str, pid: u32) {
    HANDLE_OWNER = pid;
    anim_ensure();
    CARDS = [0; 4];
    CARD_TARGET = [0; 4];
    HEADER_N = 0;
    if ctx.title != 0 {
        fw_api::obj_add_flag(ctx.title, 1);
        fw_api::obj_set_size_wh(ctx.title, 0, 0);
    }
    let _ = rect(ctx.content, 0, 0, W, H, 48, BG);

    let back = fw_api::background_image_create(ctx.content);
    if back != 0 {
        fw_api::background_image_set_source(back, back_descriptor());
        fw_api::obj_set_size_wh(back, 72, 72);
        fw_api::obj_align(back, fw_api::align::TOP_LEFT, 6, 6);
        fw_api::obj_add_flag(back, fw_api::LV_OBJ_FLAG_CLICKABLE);
        fw_api::background_image_set_pivot(back, 36, 36);
        pin(back, ctx.content);
        remember_header(back);
        BACK_OBJ = back;
        BACK_SCALE = 256;
        BACK_DOWN = false;
        fw_api::obj_add_event(back, back_press as usize as u32, 1, 0);
        fw_api::obj_add_event(back, back_release as usize as u32, 8, 0);
        fw_api::obj_add_event(back, back_cancel as usize as u32, 3, 0);
        fw_api::obj_add_event(back, back_click as usize as u32, 7, 0);
    }

    let mut card_obj: u32 = 0;
    let mut card_x: i32 = 0;
    let mut card_y: i32 = 0;
    let mut card_w: u32 = 0;
    let mut card_h: u32 = 0;
    let layer = scroll_layer(ctx.content);
    for el in data {
        if el.kind == 0 {
            if title.starts_with("暂无文件") && el.color == WHITE && el.w > 60 && el.h > 40 {
                continue;
            }
            let obj = {
                // 卡片里的小装饰块(关于页的图标)跟着卡片走，否则按下回弹它们不跟。
                let inside = card_obj != 0
                    && el.w < 300
                    && el.x >= card_x
                    && el.y >= card_y
                    && el.x < card_x + card_w as i32
                    && el.y < card_y + card_h as i32;
                if inside {
                    rect(card_obj, el.x - card_x, el.y - card_y, el.w, el.h, el.radius, el.color)
                } else {
                    rect(layer, el.x, el.y, el.w, el.h, el.radius, el.color)
                }
            };
            if el.w >= 300 && el.h >= 100 && obj != 0 {
                card_obj = obj;
                card_x = el.x;
                card_y = el.y;
                card_w = el.w;
                card_h = el.h;
                let mut slot = 4usize;
                for i in 0..4 {
                    if CARDS[i] == 0 { slot = i; break; }
                }
                if slot < 4 {
                    CARDS[slot] = obj;
                    CARD_TARGET[slot] = 0;
                    CARD_Y[slot] = el.y;
                    CARD_DOWN[slot] = false;
                    CARD_W0[slot] = el.w;
                    CARD_H0[slot] = el.h;
                    CARD_CUR[slot] = el.w;
                    CARD_X0[slot] = el.x;
                    fw_api::obj_add_flag(obj, fw_api::LV_OBJ_FLAG_CLICKABLE);
                    fw_api::obj_add_event(obj, card_press as usize as u32, 1, slot as u32);
                    fw_api::obj_add_event(obj, card_release as usize as u32, 8, slot as u32);
                    fw_api::obj_add_event(obj, card_cancel as usize as u32, 3, slot as u32);
                    fw_api::obj_add_event(obj, card_click as usize as u32, 7, slot as u32);
                }
            }
        } else {
            if el.y < 86 { continue; } // 顶栏文字最后单独画，保证在最上层
            let font = frame_face(el.size, el.weight);
            let centered = el.w >= 140
                && (el.x + el.w as i32 / 2 - 168).abs() <= 12;
            let inside_card = card_obj != 0
                && el.x >= card_x
                && el.y >= card_y
                && el.x < card_x + card_w as i32
                && el.y < card_y + card_h as i32;
            let parent = if inside_card { card_obj } else { layer };
            let tx = if inside_card { el.x - card_x } else { el.x };
            let ty = if inside_card { el.y - card_y } else { el.y };
            let text_w = if inside_card && el.x <= card_x + 40 { 230 } else { el.w };
            let obj = text(
                parent,
                el.text.as_bytes(),
                tx,
                ty,
                text_w,
                el.h,
                font,
                el.color,
                centered,
            );
            if el.y < 86 { pin(obj, ctx.content); remember_header(obj); }
        }
    }
    // 「文件操作」第三张卡(删除文件)是唯一真正有去处的一行：确认删除后落到空状态。
    if title.starts_with("文件操作") {
        CARD_TARGET[2] = Pid::QuicksandEmpty as u32;
    }
    // 图标最后画：空状态托盘要盖在中央卡片上，勾选/更多要浮在卡片上。
    draw_fade(ctx);
    draw_page_icons(ctx, title);

    // 顶栏文字最后创建：不再依赖 MOVE_TO_INDEX，内容滚动不可能盖住它。
    for el in data {
        if el.kind != 1 || el.y >= 86 { continue; }
        // 设计稿里的时间只是占位，真机替换成系统当前时间。
        let value: &[u8] = if el.size == 24 && el.y < 20 {
            header_time()
        } else {
            el.text.as_bytes()
        };
        let font = frame_face(el.size, el.weight);
        let centered = el.w >= 140
            && (el.x + el.w as i32 / 2 - 168).abs() <= 12;
        let obj = text(
            ctx.content,
            value,
            el.x,
            el.y,
            el.w,
            el.h,
            font,
            el.color,
            centered,
        );
        pin(obj, ctx.content);
        remember_header(obj);
    }
    raise_headers(ctx.content);
}

impl Page for FramePage {
    fn fill_title(&self, buf: *mut u8) {
        unsafe { put_str(buf, "\0".as_bytes()); }
    }

    fn title_mode(&self) -> u32 { 0 }

    fn geometry(&self) -> Geom { Geom::FullBleed }

    fn render(&self, ctx: &PageCtx) -> PageResult {
        unsafe { render_frame(ctx, self.data, self.title, self.pid); }
        Ok(())
    }

    fn on_click(&self, _idx: usize) {}

    fn on_tree_gone(&self) { unsafe { forget_handles(self.pid); } }

    fn on_instance_reset(&self) { unsafe { forget_handles(self.pid); } }

}

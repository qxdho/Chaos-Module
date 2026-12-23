# 裸固件地址盘点（N-01）

> 目标：为 Chaos Symbol ABI / N-02 统一符号表摸清“还有多少地址是裸字面量、在哪些文件、哪些只是注释里的历史证据”。
> 本报告由 `tools/fwauto/scan_raw_addresses.py` 生成；只读源码，不修改 `supervisor/src`。
> 完整逐条明细（含上下文/行号/列号）在 `tools/fwauto/out/raw-addresses.json`；本页只保留结论与 Top。

## 1. 结论

- 扫描 **200** 个源文件；代码裸地址 **953** 条（去重 **718** 个地址），注释地址 **491** 条（去重 **363** 个），字符串地址 **0** 条。
- `fwaddr.rs` 自身有 **107** 条地址（真源，不算待迁移）；真源之外还有 **846** 条。
- 真源之外：**126** 条是函数调用点（`transmute`/函数指针 cast/P67_NATIVE），**182** 条是 C 宏，其余多是样式/类/槽数据表。
- 其中 **37** 条已有 `fwaddr` 名字可机械替换，**108** 条能在 `reviewed.json` 找到同值已核验符号；剩下需要先立名字、补证据。
- **两套地址表没有合并**：`fwaddr` 与 `reviewed.json` 同值地址只有 **11** 个，其中同名仅 **5** 个；`reviewed.json` 的 128 个函数入口绝大多数不在 `fwaddr` 里。
- 注释里有 **297** 个地址只出现在注释（历史/反汇编证据），不参与编译；报告只做索引，不当调用目标。

## 2. 复现

在仓库根目录（`projects/Chaos-Module`）执行：

```bash
python3 tools/fwauto/scan_raw_addresses.py
# 显式参数：
python3 tools/fwauto/scan_raw_addresses.py \
  --repo . \
  --json tools/fwauto/out/raw-addresses.json \
  --md docs/RAW-ADDRESS-INVENTORY.md
```

Windows 下若 `python3` 不在 PATH，用任意 Python 3.10+ 解释器执行同一脚本；只用标准库。本次实际使用 Python 3.12（`python.exe`）。

| 范围 | 后缀 | 说明 |
|---|---|---|
| `supervisor/src/` | .rs | 主模块 Rust 业务代码 |
| `supervisor/bridge/` | .c/.h/.inc | C 连接/文件桥 |
| `supervisor/corona_vendor/` | .c/.h/.inc | Corona 原生 hook 源码 |
| `supervisor/syspatch_blur/` | .c/.h | 模糊补丁原生代码 |
| `supervisor/` 根目录 | .c/.h/.inc | corona_blur.c 与共享头 |
| 排除 | — | `supervisor/network`（第三方 lwIP）、`supervisor/target`（构建产物）、`supervisor/tests`（测试夹具）、`symbol/`（生成物） |

地址空间判定沿用 `supervisor/src/mem.rs::plausible_ptr`：

| 前缀 | 空间 | 含义 |
|---|---|---|
| `0x0C` | flash-xip | flash 代码/XIP 段 |
| `0x1C` | psram-thunk | 段 B / PSRAM 跳转壳 |
| `0x2C` | rodata-alias | 只读常量别名域 |
| `0x20` | sram | SRAM 数据/槽 |
| `0x00` | sram-low | 低地址 SRAM 真身（Thumb 入口常见） |

只收 8 位十六进制常量（允许 `0x0C58_8629` 这种下划线分组）。另有 **10** 条 `0x00` 低值数字常量（页面 key/flag/UUID/magic，如 `0x00010000`、`0x0014_0001`）被分到 JSON 的 `non_address`，不进代码地址清单；原因是它们在 `0x0020_0000` 以下，不像 SRAM 真身入口。

## 3. 统计

### 3.1 代码 vs 注释 vs 字符串

| 分类 | 条数 | 去重地址 | 是否参与编译 |
|---|---|---|---|
| 代码 | 953 | 718 | 是 |
| 注释 | 491 | 363 | 否 |
| 字符串 | 0 | 0 | 否（日志/提示文本） |
| 代码外低值常量 | 10 | 10 | 否（已分流） |

### 3.2 代码地址的空间与写法

| 地址空间 | 条数 |
|---|---|
| flash-xip | 452 |
| psram-thunk | 39 |
| rodata-alias | 42 |
| sram | 395 |
| sram-low | 25 |

| 类别 | 代码条数 | 说明 |
|---|---|---|
| `transmute` | 126 | 函数指针转换，优先迁移 |
| `C macro` | 182 | C `#define`，bridge/native |
| `const` | 198 | Rust/C 常量声明 |
| `cast` | 101 | `as usize` / `(uintptr_t)` / P67_NATIVE |
| `other` | 346 | 数据表元素、比较/边界、普通引用 |

### 3.3 目录 Top（代码，含真源）

| 目录 | 条数 |
|---|---|
| supervisor/src | 330 |
| supervisor/src/fw_api | 280 |
| supervisor/corona_vendor/include | 146 |
| supervisor/corona_vendor/src | 125 |
| supervisor/bridge | 38 |
| supervisor | 33 |
| supervisor/src/page | 1 |

### 3.4 文件 Top（代码，含真源）

| 文件 | 条数 |
|---|---|
| `supervisor/src/font_apply.rs` | 229 |
| `supervisor/corona_vendor/include/resource_hook_target.h` | 146 |
| `supervisor/src/fw_api/fwaddr.rs` | 107 |
| `supervisor/src/fw_api/gfx.rs` | 55 |
| `supervisor/corona_vendor/src/p67_backgrounds.inc` | 53 |
| `supervisor/src/fw_api/home.rs` | 39 |
| `supervisor/src/fw_api/sys.rs` | 30 |
| `supervisor/corona_vendor/src/p67_battery.inc` | 24 |
| `supervisor/corona_vendor/src/p67_blur_native.inc` | 21 |
| `supervisor/corona_vendor/src/p67_launcher.inc` | 20 |
| `supervisor/src/system_version.rs` | 20 |
| `supervisor/control_center_buttons.inc` | 18 |
| `supervisor/corona_blur.c` | 14 |
| `supervisor/src/quickapp_animation.rs` | 14 |
| `supervisor/bridge/android_radio.inc` | 13 |
| `supervisor/bridge/chaos_io.c` | 13 |
| `supervisor/src/settings_entry.rs` | 13 |
| `supervisor/bridge/bridge.c` | 12 |
| `supervisor/src/state.rs` | 12 |
| `supervisor/src/fw_api/picker.rs` | 11 |

### 3.5 注释 Top

| 文件 | 注释条数 |
|---|---|
| `supervisor/src/fw_api/gfx.rs` | 129 |
| `supervisor/src/font_apply.rs` | 109 |
| `supervisor/src/fw_api/sys.rs` | 92 |
| `supervisor/src/fw_api/picker.rs` | 21 |
| `supervisor/src/icon_apply.rs` | 18 |
| `supervisor/src/res_hook.rs` | 15 |
| `supervisor/src/state.rs` | 14 |
| `supervisor/src/fw_api/fwaddr.rs` | 10 |
| `supervisor/src/font_hot.rs` | 8 |
| `supervisor/src/fw_api/fs.rs` | 8 |
| `supervisor/src/fw_api/event.rs` | 7 |
| `supervisor/src/ipc.rs` | 7 |

## 4. Top 风险文件与代表性条目

### 4.1 函数入口调用点（按文件）

这是最该先迁的一类：调用点直接 `transmute(0x...)` 或把常量 cast 成函数指针，地址错一位/目标切错就崩。

| 文件 | 调用点 | 该文件代码总数 | C 宏 |
|---|---|---|---|
| `supervisor/corona_vendor/src/p67_backgrounds.inc` | 19 | 53 | 2 |
| `supervisor/corona_vendor/src/p67_battery.inc` | 19 | 24 | 4 |
| `supervisor/corona_vendor/src/p67_blur_native.inc` | 16 | 21 | 0 |
| `supervisor/control_center_buttons.inc` | 13 | 18 | 1 |
| `supervisor/src/fw_api/gfx.rs` | 13 | 55 | 0 |
| `supervisor/corona_vendor/src/p67_launcher.inc` | 12 | 20 | 3 |
| `supervisor/src/fw_api/glass.rs` | 7 | 10 | 0 |
| `supervisor/src/fw_api/sys.rs` | 6 | 30 | 0 |
| `supervisor/corona_vendor/src/p67_blur.inc` | 4 | 7 | 0 |
| `supervisor/src/fw_api/picker.rs` | 4 | 11 | 0 |
| `supervisor/src/fw_api/home.rs` | 3 | 39 | 0 |
| `supervisor/src/settings_entry.rs` | 3 | 13 | 0 |
| `supervisor/src/time_set.rs` | 3 | 5 | 0 |
| `supervisor/src/quickapp_exit.rs` | 2 | 6 | 0 |
| `supervisor/src/fw_api/event.rs` | 1 | 7 | 0 |

### 4.2 C 宏（按文件）

| 文件 | C 宏数 |
|---|---|
| `supervisor/corona_vendor/include/resource_hook_target.h` | 146 |
| `supervisor/bridge/chaos_io.c` | 13 |
| `supervisor/bridge/bridge.c` | 11 |
| `supervisor/corona_vendor/src/p67_battery.inc` | 4 |
| `supervisor/corona_vendor/src/p67_launcher.inc` | 3 |
| `supervisor/corona_blur.c` | 2 |
| `supervisor/corona_vendor/src/p67_backgrounds.inc` | 2 |
| `supervisor/control_center_buttons.inc` | 1 |

C 侧最典型的是 `supervisor/bridge/chaos_io.c` 的 13 个 `#define FW_*`（`FW_OPEN`…`FW_ERRNO`），以及 `corona_vendor/include/resource_hook_target.h` 的 146 个 `RH_FW_*`。它们没有使用 `symbol/10p-3.101.043/firmware.h`，与 Rust 的 `fwaddr` 各写一遍。

### 4.3 数据表/槽地址大文件（不是函数入口，机械但量大）

| 文件 | 表内地址数 | 性质 |
|---|---|---|
| `supervisor/src/font_apply.rs` | 228 | 样式对象表 |
| `supervisor/src/fw_api/home.rs` | 19 | 数据/槽常量 |
| `supervisor/src/system_version.rs` | 14 | 数据/槽常量 |
| `supervisor/bridge/android_radio.inc` | 11 | 数据/槽常量 |
| `supervisor/corona_vendor/src/p67_backgrounds.inc` | 10 | native 槽/类/字符串表 |
| `supervisor/src/settings_entry.rs` | 8 | 数据/槽常量 |
| `supervisor/corona_blur.c` | 5 | 数据/槽常量 |
| `supervisor/corona_vendor/src/p67_launcher.inc` | 4 | native 槽/类/字符串表 |

`supervisor/src/font_apply.rs` 的 229 条（其中 228 条归为 `other/reference`）集中在 `EXTRA_STYLES` 与 132 条样式表；它们是 RAM 样式对象地址，不是可调用函数。这类表应进符号表的 `data`/`slot`，不要加 Thumb bit。

### 4.4 已有 `fwaddr` 名字、只差替换的条目

| 位置 | 地址 | 现有名字 | 类别 |
|---|---|---|---|
| `supervisor/bridge/bridge.c`:13 | `0x0C587ED1` | `fwaddr::LV_TIMER_CREATE` | C macro |
| `supervisor/bridge/chaos_io.c`:18 | `0x0C1D05E9` | `fwaddr::CAPTURE_MKDIR` | C macro |
| `supervisor/bridge/chaos_io.c`:19 | `0x0C1D12E9` | `fwaddr::CAPTURE_RENAME` | C macro |
| `supervisor/bridge/chaos_io.c`:21 | `0x0C1E45BD` | `fwaddr::NSH_ERRNO_LOCATION` | C macro |
| `supervisor/corona_blur.c`:129 | `0x0C517D9D` | `fwaddr::LAUNCHER_POSITION_EVENT` | C macro |
| `supervisor/corona_blur.c`:135 | `0x0C517D9D` | `fwaddr::LAUNCHER_POSITION_EVENT` | C macro |
| `supervisor/corona_blur.c`:275 | `0x201102D9` | `fwaddr::LAUNCHER_TRANSITION_SLOT` | other |
| `supervisor/corona_blur.c`:281 | `0x201102D9` | `fwaddr::LAUNCHER_TRANSITION_SLOT` | other |
| `supervisor/corona_blur.c`:293 | `0x201102D9` | `fwaddr::LAUNCHER_TRANSITION_SLOT` | other |
| `supervisor/corona_blur.c`:501 | `0x201102D9` | `fwaddr::LAUNCHER_TRANSITION_SLOT` | other |
| `supervisor/corona_launcher_rebind.inc`:18 | `0x201102D9` | `fwaddr::LAUNCHER_TRANSITION_SLOT` | other |
| `supervisor/corona_vendor/include/resource_hook_target.h`:96 | `0x2CCE61EC` | `fwaddr::IMAGE_CLASS` | C macro |
| `supervisor/corona_vendor/src/p67_backgrounds.inc`:104 | `0x2CCE61EC` | `fwaddr::IMAGE_CLASS` | other |
| `supervisor/corona_vendor/src/p67_launcher.inc`:6 | `0x201102EC` | `fwaddr::LAUNCHER_GRID_SLOT` | C macro |
| `supervisor/corona_vendor/src/p67_launcher.inc`:7 | `0x201102DC` | `fwaddr::LAUNCHER_SNAPSHOT_SLOT` | C macro |
| `supervisor/corona_vendor/src/p67_launcher.inc`:8 | `0x0C517D9D` | `fwaddr::LAUNCHER_POSITION_EVENT` | C macro |
| `supervisor/corona_vendor/src/p67_launcher.inc`:192 | `0x201102D9` | `fwaddr::LAUNCHER_TRANSITION_SLOT` | other |
| `supervisor/corona_vendor/src/p67_launcher.inc`:209 | `0x201102D9` | `fwaddr::LAUNCHER_TRANSITION_SLOT` | other |
| `supervisor/corona_vendor/src/p67_launcher.inc`:212 | `0x201102F4` | `fwaddr::LAUNCHER_ROOT_SLOT` | other |
| `supervisor/corona_vendor/src/p67_launcher.inc`:214 | `0x2CD2024C` | `fwaddr::LAUNCHER_GRID_CLASS` | other |
| `supervisor/corona_vendor/src/p67_launcher.inc`:249 | `0x201102D9` | `fwaddr::LAUNCHER_TRANSITION_SLOT` | other |
| `supervisor/src/background_surfaces.rs`:21 | `0x2CCE61EC` | `fwaddr::IMAGE_CLASS` | const |
| `supervisor/src/desktop_scale.rs`:68 | `0x201102EC` | `fwaddr::LAUNCHER_GRID_SLOT` | const |
| `supervisor/src/fw_api/dynamic_icon.rs`:136 | `0x201102EC` | `fwaddr::LAUNCHER_GRID_SLOT` | const |
| `supervisor/src/fw_api/gfx.rs`:490 | `0x0C8603B1` | `fwaddr::MFONT_CREATE_NAMED` | transmute |
| `supervisor/src/fw_api/home.rs`:53 | `0x201102F4` | `fwaddr::LAUNCHER_ROOT_SLOT` | other |
| `supervisor/src/fw_api/home.rs`:98 | `0x201102F4` | `fwaddr::LAUNCHER_ROOT_SLOT` | other |
| `supervisor/src/fw_api/home.rs`:203 | `0x2CCE61EC` | `fwaddr::IMAGE_CLASS` | const |
| `supervisor/src/fw_api/home.rs`:234 | `0x2CCE61EC` | `fwaddr::IMAGE_CLASS` | const |
| `supervisor/src/fw_api/picker.rs`:24 | `0x0CA67835` | `fwaddr::ZOOM_PICKER_CREATE` | const |

（仅列前 30 条；其余 7 条见 JSON 的 `fwaddr_alias` 字段。）

### 4.5 已能在 `reviewed.json` 找到同值符号的调用点（示例）

| 位置 | 地址 | reviewed 符号 | 上下文 |
|---|---|---|---|
| `supervisor/bridge/android_radio.inc`:252 | `0x0C3AF3E9` | `bt_adapter_register` | radio_gap_registered=FN(0x0c3af3e9u,uint32_t (*)(void *,const uint32_t *))(radio_adapter,… |
| `supervisor/bridge/bridge.c`:13 | `0x0C587ED1` | `lv_timer_create` | #define L2_TIMER 0x0c587ed1u |
| `supervisor/bridge/bridge.c`:14 | `0x0C588129` | `lv_timer_del` | #define L2_TIMER_DELETE 0x0c588129u |
| `supervisor/bridge/chaos_io.c`:9 | `0x0C1D0A29` | `open` | #define FW_OPEN        ((uintptr_t)0x0C1D0A29u) |
| `supervisor/bridge/chaos_io.c`:10 | `0x0C1B9D81` | `close` | #define FW_CLOSE       ((uintptr_t)0x0C1B9D81u) |
| `supervisor/bridge/chaos_io.c`:11 | `0x0C1D129D` | `read` | #define FW_READ        ((uintptr_t)0x0C1D129Du) |
| `supervisor/bridge/chaos_io.c`:12 | `0x0C1D2641` | `write` | #define FW_WRITE       ((uintptr_t)0x0C1D2641u) |
| `supervisor/bridge/chaos_io.c`:13 | `0x0C1D0525` | `lseek` | #define FW_LSEEK       ((uintptr_t)0x0C1D0525u) |
| `supervisor/bridge/chaos_io.c`:14 | `0x0C1E4529` | `opendir` | #define FW_OPENDIR     ((uintptr_t)0x0C1E4529u) |
| `supervisor/bridge/chaos_io.c`:15 | `0x0C1E4591` | `readdir` | #define FW_READDIR     ((uintptr_t)0x0C1E4591u) |
| `supervisor/bridge/chaos_io.c`:16 | `0x0C1E4565` | `closedir` | #define FW_CLOSEDIR    ((uintptr_t)0x0C1E4565u) |
| `supervisor/bridge/chaos_io.c`:17 | `0x0C1EABE1` | `remove` | #define FW_REMOVE      ((uintptr_t)0x0C1EABE1u) |
| `supervisor/bridge/chaos_io.c`:18 | `0x0C1D05E9` | `mkdir` | #define FW_MKDIR       ((uintptr_t)0x0C1D05E9u) |
| `supervisor/bridge/chaos_io.c`:19 | `0x0C1D12E9` | `rename` | #define FW_RENAME      ((uintptr_t)0x0C1D12E9u) |
| `supervisor/bridge/chaos_io.c`:20 | `0x0C1D1E9D` | `stat` | #define FW_STAT        ((uintptr_t)0x0C1D1E9Du) |

（共 108 条；只表示地址同值，原型/结构仍需按目标核对。）

## 5. 注释里的历史地址

注释地址 **491** 条，其中 **297** 个地址只存在于注释，不参与编译；可作为 N-02 的 evidence，但不能直接当调用目标。

| 地址 | 出现次数 | 示例位置 | 上下文 |
|---|---|---|---|
| `0x0C0C0000` | 22 | `supervisor/src/fw_api/gfx.rs`:21 | /// fw_addr: 0x004C8628  (文件偏移; VA = +0x0C0C0000, 指针 \|=1) |
| `0x0C4BF87C` | 7 | `supervisor/src/font_apply.rs`:198 | //   ldr r0,=<全局样式 0x2010CE74> ; bl 0x0C4BF87C(取该样式的 text_font 属性) |
| `0x0C587B38` | 5 | `supervisor/src/font_apply.rs`:159 | // style_set_font(0x0C587B38) / obj_add_style(0x0C5889F0) 三处都查不到(后两个只出现在 |
| `0x2010CE74` | 5 | `supervisor/src/font_apply.rs`:198 | //   ldr r0,=<全局样式 0x2010CE74> ; bl 0x0C4BF87C(取该样式的 text_font 属性) |
| `0x20111B90` | 4 | `supervisor/src/appmgr/detail.rs`:508 | // 表没初始化（真机上 0x20111B90 常为 NULL）时先拉起 proxyquickapp 一次。 |
| `0x0C5891A8` | 4 | `supervisor/src/confirm_pop.rs`:13 | //      固件登记单例是 `bl 0x0C5891A8(holder)` 取**槽指针**再写, 取槽函数在已清零的 |
| `0x2010CEF8` | 4 | `supervisor/src/font_apply.rs`:212 | ///   0x201133A4 <- 0x2010CE74(32)   0x20118D44 <- 0x2010CEF8(28) |
| `0x2010C1C0` | 4 | `supervisor/src/font_apply.rs`:385 | //   0x0C4B9DA2 r0=r5+0x1f0   ; bl 0x0C587B38(写进派生样式)     ; r5 = 0x2010C1C0 |
| `0x0C8603B0` | 4 | `supervisor/src/font_apply.rs`:833 | // `pm` 本体 —— `vg_font_create_core`(0x0C8603B0) 在 0x0C8603EC 用 `ldr r0,[r3,#0x1c]` |
| `0x0C85F6CC` | 4 | `supervisor/src/font_apply.rs`:834 | // 取到 pm 后直接把它当第一参交给 0x0C85F6CC 遍历(`bl 0xc589050` 取头/尾 + `bl 0xc588810` |

注释最集中的是 `gfx.rs`（129 条）、`font_apply.rs`（109 条）、`sys.rs`（92 条）和 `fwaddr.rs` 的取证段落；这些注释解释了“为什么是这个地址”，迁移时应随表一起保留，不要删。

## 6. 现状判断

### 6.1 已经走名字的

- `supervisor/src/fw_api/fwaddr.rs` 按目标分三段：t043 **83** 条、tp65 **24** 条、p65_style **15** 条。p65_style 是样式属性号（`0x01`…`0x5A`），不是地址；真源地址共 **107** 条（另有 15 条样式属性号）。
- 源码里 `fwaddr::` 被引用 **71** 次，覆盖 **57** 个常量名；`fwaddr` 自身有 **65** 个名字暂未被引用（`#![allow(dead_code)]` 的对照表/预留锚点）。
- 构建期生成绑定：`symbol/10p-3.101.043/reviewed.json` 有 **136** 条记录（function 128, global 6, string 2，去重 **129** 个地址）。supervisor 按名字消费的只有启动链 6 个 `FW_*` 和 `plugin_live.rs` 的 **2** 个 `SYM_*`；`CHAOS_SYM_*` 在源码里出现 **0** 次——生成的 C 头文件目前没人用。
- `symbol/README.md` 的“128 条核验导出”指的是 128 个 function；加上 6 个 global、2 个 string 才是 reviewed.json 的 136 条。它是符号资料，不是 ABI 全覆盖。
- `tools/firmware_symbols.py` 已经是“符号表生成器”的雏形：只导出 `reviewed.json` 里通过审批的记录，用 AP SHA-256 拒绝跨固件复用，函数强制 Thumb bit、global/data/string 原样；当前完整构建只放行 `10p-3.101.043`，并要求 6 个启动绑定齐全。但它生成的 `firmware.rs`/`firmware.h` 没有接进 `fwaddr` 和 bridge，所以现在仍是“生成器 + 手写表”两套。

### 6.2 还是裸地址的

- 真源之外 **846** 条：按类别 C macro 182、cast 101、const 198、other 346、transmute 126。
- `supervisor/src/fw_api/*` **163** 条，业务 Rust **325** 条，bridge **34** 条，native hook **287** 条。
- `fwaddr` 与 `reviewed.json` 只在 11 个地址上重合、同名 5 个；`fwaddr` 有 **96** 个地址在 reviewed 里没有同值记录。这说明现在不是“一份表两种语言”，而是“两套表各自演进”。

### 6.3 数据/槽/结构偏移，不是函数入口

- `_SLOT`（RAM 槽地址）5 个：`APP_RETURN_HOME_SLOT`、`LAUNCHER_GRID_SLOT`、`LAUNCHER_ROOT_SLOT`、`LAUNCHER_SNAPSHOT_SLOT`、`LAUNCHER_TRANSITION_SLOT`。
- `_CLASS`（类描述符指针）3 个：`LAUNCHER_GRID_CLASS`、`IMAGE_CLASS`、`LV_LABEL_CLASS`。
- `SCREEN_DIMMER_TIMEOUT`（`0x2013_F43C`）、`SCREEN_TOUCH_PALM`（`0x2013_F43A`）、`VIBRATION_MUTED`（`0x2011_942E`）是屏幕服务/震动开关的**字段地址**，`fw_api/sys.rs` 用 `read_volatile`/`write_volatile` 读写；`APP_RETURN_HOME_SLOT` 是取回调的槽。
- `p65_style` 的 15 个是**样式属性号**，既不是地址也不是槽；N-02 要单列 `style_prop`。
- 这些在符号表里必须标 `data`/`slot`/`class`/`field`，不能一律 `function`；否则会错误地给数据地址 `|1`，或按函数原型调用。

## 7. 建议迁移批次

| 批次 | 范围 | 条数 | 动作 | 放行条件 |
|---|---|---|---|---|
| B0 | `fwaddr.rs`（真源） | 107 | 不动；补注释/证据，作为其余批次的名字来源 | `assert!` 与目标开关保持 |
| B1 | 真源之外、已有 `fwaddr` 别名 | 37 | 字面量换 `fwaddr::NAME`；C 侧换生成头 | 逐个确认 bit0/类型；构建通过 |
| B2 | `supervisor/src/fw_api/*` 其余 | 163 | 先补 `fwaddr` 名字，再替换；优先 `transmute` | 地址/原型/等级进表 |
| B3 | `supervisor/src/*` 业务模块 | 325 | 按 B2 规则；禁止业务层直接 `transmute` | `fw_api` 包装先行 |
| B4 | `supervisor/bridge/*` | 34 | `#define FW_*` 改 `CHAOS_SYM_*` / `firmware.h` | C 编译 + ABI 探针 |
| B5 | `corona_vendor` / `syspatch_blur` | 287 | native hook 地址进表；带目标门控 | 反编译证据 + 真机/模拟器 |
| B6 | 注释/字符串 | 491 | 只归档为 evidence，不改代码 | 无 |

顺序建议：B1（机械、可验证）→ B2/B3 把 `fw_api` 的 `transmute` 清零 → B4/B5 等 Link/符号表接口稳定后再做。每批独立提交、独立回滚；不要和 `chaos_link.ko` 拆分混在一起。

## 8. 下一步 N-02：统一符号表字段建议

把 `symbol/<target>/reviewed.json`、`fwaddr.rs`、C 宏合并成一张带目标维度的表，生成 Rust/C 两份绑定。最小字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `name` | string | 稳定符号名（大写下划线；与旧名/别名分开） |
| `kind` | enum | `function` / `data` / `slot` / `class` / `field` / `style_prop` / `range_const` / `string` |
| `signature` | string | C 原型或 `u32`/`[u8; N]`；函数必须写参数与返回 |
| `address` | u32 | 运行期 VA；函数保留 Thumb bit（bit0=1）并显式标注 |
| `section` | enum | `text` / `psram-alias` / `rodata-alias` / `sram` / `sram-low` / `n/a` |
| `evidence` | object | 证据 id、来源文件/反汇编地址、验证等级、审批状态 |
| `adapter` | enum | `fwaddr` / `firmware_target` / `bridge-c` / `native-hook` / `none` |
| `target` | string | `10p-3.101.043` 等；一符号一条，不跨目标复用 |
| `aliases` | string[] | 旧名/固件符号名（如 `init_buffer`） |
| `status` | enum | `reviewed` / `probe-required` / `forbidden` / `deprecated` |

示例：

```json
{
  "name": "APP_LAUNCHER_ADD",
  "kind": "function",
  "signature": "int app_launcher_add(uint32_t app_id)",
  "address": "0x0C513A45",
  "section": "text",
  "target": "10p-3.101.043",
  "evidence": {
    "level": "STATIC_RECOVERED",
    "source": "fwaddr.rs t043; reviewed.json aliases app_launcher_add/chaos_init_buffer",
    "disasm": "0x0C513A45"
  },
  "adapter": "fwaddr",
  "aliases": [
    "app_launcher_add",
    "chaos_init_buffer"
  ],
  "status": "reviewed"
}
```

生成器按 `kind` 决定是否 `|1`：`function` 强制 Thumb bit，`data`/`slot`/`class`/`field` 原样。这样 N-01 的清单可以直接当 N-02 的输入。

## 9. 误报与边界

- **`0x00` 段低值**：10 条 8 位常量被分流到 `non_address`（页面 key/flag/UUID/magic，如 `0x00010000`、`0x0014_0001`、`0x00014A10`）；它们不是 SRAM 入口。
- **地址算术**：`0x004C_7ED0 + 0x0C0C_0000 + 1` 会拆成两个常量；`0x0C0C_0000`/`0x0C00_0000` 被标 `flash-base`（3 条），是基址不是入口。
- **比较/边界常量**：`>= 0x20000000`、`<= 0x2400FFFF` 是地址空间门限，角色 `comparison`，不是可调用地址。
- **注释 vs 代码**：按逐字符词法区分 `//`、`/* */`（Rust 支持嵌套）和字符串；注释地址只进 `comments` 数组，不会混进代码清单。
- **字符串**：日志/错误文本里的地址单独放 `strings`；本次为 0 条。
- **没有扫描**：`symbol/*` 生成物、`installer/`、`plugins/`、`supervisor/network`、`supervisor/tests`。这些要么是生成结果，要么不是固件 ABI 面。
- **Thumb bit**：扫描不自动 `|1`，只给 `thumb_bit` 原值；是否强制由 N-02 的 `kind` 决定。
- **静态扫描不证明可调用**：命中只说明源码写了这个数，不代表当前固件/结构下安全；迁移前仍要按 `fwaddr.rs` 头部规则补独立证据。


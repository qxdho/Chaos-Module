-- chaos_sup 原生应用安装器
-- 流程约束：
-- 1. 不做 rmmod。模块已加载时只更新磁盘文件，重启后加载更新。
--    根因: rmmod 释放模块内存，但 app 注册链表的条目留在原地悬空 → 切表盘时
--    launcher 遍历到悬空回调 → 崩。
-- 2. 每条命令一个独立 timer 拍，让 miwear 的事件循环在两个注册阶段之间转一圈。
-- 3. 文件部署通过协程分批推进；各注册步骤仍隔开事件循环。
-- 4. 完整状态与错误保留在有上限的内存日志，不逐条写闪存。

local lvgl = require("lvgl")

-- ===== 视觉: macOS 毛玻璃(vibrancy) 的单屏翻译 =====
-- Web 上的 backdrop-blur / hover / transition-colors / 三栏布局, 在 336x480 的单屏 LVGL
-- 上没有对应物, 所以按这套风格的**核心理念**翻译:
--   层级即色彩 —— 不用渐变和发光, 纯靠背景深浅区分层级;
--   1px 哲学  —— 所有分隔都是 1px 边框, 不用阴影制造深度;
--   无装饰主义 —— 没有渐变、没有发光、没有动画。
-- 三栏 -> 单屏的三级层次: 页面底(最深) / 卡片(中间) / 按钮与高亮块(表面)。
-- 硬约束: 背景只用下面三个灰阶; 强调色与状态色**只用于文字**, 绝不作为背景;
--         圆角上限 12, 只有按钮按下面 V_R 处的说明破例; 边框一律 1px;
--         不要阴影与动画。
-- 字体: 只用系统自带的无衬线 MiSans-Regular(标题不走衬线, 原因见 F_BODY 处的说明)。
local V_DEEP  = 0x1C1C1E   -- #1c1c1e 最深: 页面底
local V_MID   = 0x2C2C2E   -- #2c2c2e 中间: 卡片
local V_SURF  = 0x3A3A3C   -- #3a3a3c 表面: 按钮
local V_LINE  = 0x3C3C3E   -- 表面上的 1px 边框
local V_LINE2 = 0x2A2A2C   -- 最深上的 1px 边框
local V_TXT   = 0xF2F2F2   -- 主要文字(最亮一档)
local V_TXT2  = 0xB3B3B3   -- 次要文字
local V_TXT3  = 0x666666   -- 弱化文字
local V_ACC   = 0x0A84FF   -- 系统强调色(仅文字高亮)
-- 主按钮底的强调蓝: 禁止的是 #0a84ff 那类高亮色作底, 标准按钮蓝允许做背景。
-- 界面全是灰时认不出哪个是主操作, 主按钮就用这一档蓝。
local V_ACC_BG = 0x2563EB
local V_OK    = 0x30D158   -- 成功(仅文字)
local V_WARN  = 0xFFD60A   -- 提醒(仅文字)
local V_ERR   = 0xFF453A   -- 失败(仅文字)
-- 圆角 24: 高于上面那条 12 的上限, 这是按按钮实际尺寸定的刻意取值, 不要按上限改回 12。
-- 边界: 按钮高 64px, 圆角到 32(高度的一半)就成胶囊形, 那种形状不用, 不要再往上加。
local V_R     = 24
-- 字体: 只用系统自带的 MiSans-Regular。
-- 标题本想走衬线, 但手环上唯一可能的衬线字体是侧载上来的文楷, 而它的 face 只在美化页
-- 手动点过"重新应用文楷"之后才登记 —— 重启后没点过就登记不上, 建 face 会回退默认
-- 字体, 中文直接变空白豆腐块、字还变小(实测踩过)。
-- 所以标题也走系统字体, 层级靠**字号与颜色**建立。
local F_BODY  = "MiSans-Regular"

local SUPERVISOR_RESOURCE = SCRIPT_PATH .. "chaos_sup.bin"
local SUPERVISOR_PATH = "/data/chaos/sup.ko"
-- 可选测试资源: 只有 link-stage1 测试包会带; 正式包没有该文件时整段跳过。
local LINK_RESOURCE = SCRIPT_PATH .. "chaos_link.bin"
local LINK_PATH = "/data/chaos/chaos_link.ko"
local ICON_RESOURCE = SCRIPT_PATH .. "chaos_icon.bin"
local SETTINGS_ICON_RESOURCE = SCRIPT_PATH .. "chaos_icon_settings.bin"
local BACK_RESOURCE = SCRIPT_PATH .. "back_b.bin"
local ICON_PATH = "/data/chaos/chaos_icon.bin"
local SETTINGS_ICON_PATH = "/data/chaos/chaos_icon_settings.bin"
local BACK_PATH = "/data/chaos/back_b.bin"
local DATA_DIR = "/data/chaos"
local DEVICE_PATH = "/dev/chaos"
-- Connection 模块的状态块(由 chaos_link.ko 注册, 见 docs/27 WP1 L-02)。
-- 本阶段只做只读体检: 存在即"已加载"; 状态块布局定了之后再解析版本。
local LINK_DEVICE_PATH = "/dev/chaos_link"

local CMD_MAGIC = 0x53484331           -- "1CHS"
local STATUS_MAGIC = 0x53484332        -- "2CHS"
local STATUS_VERSION = 0x43485302      -- "CHS2"
local CMD_BOOT_DQ = 0x53484333
local CMD_INSTALL = 2
local STATUS_SIZE = 192
local STATE_ACTIVE = 1

local status_label
-- 运行器状态: runner = 当前执行中的 timer;
-- started_once = 本次会议跑过没有(一个模块只能装一次, 跑过必须重启);
-- wipe_armed = 清除按钮的两段式确认闸。
local runner
local as_set, check_refresh
local runner_mode
local started_once = false
local wipe_armed = false

-- 状态行是单行居中(卡片 304 宽 / 22px 字): 超宽会被屏幕裁掉, 显示前按"半角宽度"截断。
-- 中文/全角算 2 个单位, ASCII 算 1; 上限 26 个单位 = 13 个汉字 = 286px。
-- 拼接出来的消息(如 "更新失败: " .. err)单条看都不长、拼起来会超, 所以截断放在显示层。
local function fit_status(text)
  local s = tostring(text)
  local units, i = 0, 1
  while i <= #s do
    local b = s:byte(i)
    local len = (b >= 0xF0 and 4) or (b >= 0xE0 and 3) or (b >= 0xC0 and 2) or 1
    local w = (len >= 3) and 2 or 1
    if units + w > 26 then return s:sub(1, i - 1) .. "…" end
    units = units + w
    i = i + len
  end
  return s
end

-- 日志按显示宽度拆行，最多保留 96 行；不保留无限增长的错误字符串。
local log_lines = {}
local log_label, log_title
local log_page = 1
local log_visible = false
local LOG_ROWS = 8
local function refresh_log()
  if not log_label then return end
  local pages = math.max(1, math.ceil(#log_lines / LOG_ROWS))
  log_page = math.max(1, math.min(log_page, pages))
  local lines = {}
  for i = (log_page - 1) * LOG_ROWS + 1, math.min(log_page * LOG_ROWS, #log_lines) do
    lines[#lines + 1] = log_lines[i]
  end
  log_title:set { text = "安装日志 " .. log_page .. "/" .. pages }
  log_label:set { text = #lines > 0 and table.concat(lines, "\n") or "暂无日志" }
end
local function append_log(message)
  local text = tostring(message):gsub("[\r\n]", " ")
  local first, i, units, rows = 1, 1, 0, 0
  while i <= #text and rows < 12 do
    local byte = text:byte(i)
    local length = byte >= 0xF0 and 4 or byte >= 0xE0 and 3 or byte >= 0xC0 and 2 or 1
    local width = length >= 3 and 2 or 1
    if units + width > 26 then
      log_lines[#log_lines + 1] = text:sub(first, i - 1)
      first, units, rows = i, 0, rows + 1
    end
    units = units + width; i = i + length
  end
  if first < i then log_lines[#log_lines + 1] = text:sub(first, i - 1) end
  if i <= #text then log_lines[#log_lines + 1] = "（该条日志过长，已截断）" end
  while #log_lines > 96 do table.remove(log_lines, 1) end
  if log_visible then refresh_log() end
end
local function set_status(text, color)
  append_log(text)
  if status_label then status_label:set { text = fit_status(text), text_color = color or V_TXT2 } end
end
local function cooperate()
  local thread, main = coroutine.running()
  if thread and not main then coroutine.yield() end
end

-- 把参数变成 POSIX 安全的单引号字面量。单引号内部没有任何转义机制,
-- 遇到引号只能"关引号 + 转义引号 + 重开引号"。
local function quote_arg(value)
  local pieces = { "'" }
  for ch in tostring(value):gmatch(".") do
    if ch == "'" then
      pieces[#pieces + 1] = "'\\''"
    else
      pieces[#pieces + 1] = ch
    end
  end
  pieces[#pieces + 1] = "'"
  return table.concat(pieces)
end

local function exec(cmd)
  append_log(cmd)
  print("[chaos-installer] " .. cmd)
  local rc = os.execute(cmd)
  return rc == true or rc == 0
end

-- 读整个小文件。这个 Lua 运行时没有 popen, 命令输出全靠重定向到临时文件再读回来。
local function read_all(path, mode)
  if type(io) ~= "table" then return nil end
  local open = io.open
  if type(open) ~= "function" then return nil end
  local fh = open(path, mode or "rb")
  if not fh then return nil end
  local body = fh:read("*a")
  fh:close()
  return body
end

-- 语言检测: getprop <键> 含 "zh" = 中文界面。
-- 只留两个布尔量: lang_seen(有没有读到过任何语言属性, 决定是否走 fallback)、
-- lang_zh(是不是中文, 决定发 0x18 还是 0x19)。
local LANG_OUTPUT = "/data/chaos/lang.txt"
local lang_zh = false
local lang_seen = false
local function detect_language()
  local candidates = {"persist.locale", "ro.system.language", "persist.sys.language", "persist.sys.locale", "ro.product.locale", "sys.language", "ro.product.language", "persist.sys.language_code", "ro.miwear.language"}
  for _, k in ipairs(candidates) do
    exec("getprop " .. k .. " > " .. LANG_OUTPUT)
    local raw = read_all(LANG_OUTPUT, "r")
    if type(raw) == "string" and #raw > 0 then
      local v = raw:gsub("%s+$", "")
      if #v > 0 then
        lang_seen = true
        if not lang_zh and (v:match("zh") or v:match("CN") or v:match("Chinese") or v:match("chinese")) then lang_zh = true end
      end
    end
  end
  -- 备选: getprop 无参全量 dump, 筛含 lang/locale 的行
  if not lang_seen then
    exec("getprop > /data/chaos/allprop.txt")
    local all = read_all("/data/chaos/allprop.txt", "r")
    if type(all) == "string" then
      for line in all:gmatch("[^\\r\\n]+") do
        local low = line:lower()
        if low:match("lang") or low:match("locale") then
          lang_seen = true
          if not lang_zh and (low:match("zh") or low:match("cn") or low:match("chinese")) then lang_zh = true end
        end
      end
    end
  end
  -- 两种方法都得靠临时文件把 getprop 的输出绕回 Lua（这个运行时没有 popen）。
  -- 用完就删, 设备上不留残留文件。
  -- 一条命令只删一个路径: NuttX NSH 的 rm 不接受多个参数(会回
  -- "nsh: rm: too many arguments"), 之前这里一次删两个, 模拟器上安装流程
  -- 直接断在这一步, 后面 insmod 与注册链全没跑到。
  exec("rm -f " .. LANG_OUTPUT)
  exec("rm -f /data/chaos/allprop.txt")
end
local FONT_RESOURCE = SCRIPT_PATH .. "lxgw.ttf"
local FONT_DIR = "/data/chaos/font"
-- 只需要 2 个名字。实测确认生效的机制是"用系统没见过的名字建 face
-- + 把 face 写回样式对象"; 而"改字体记录指向"那条路无效。
-- 多铺名字只是占空间: 14 名 x 3.4MB = 48MB, 且本设备文件系统不支持硬链接
-- (ln 失败退化成写副本), 实测多占 50MB。
local FONT_NAMES = {
  "ChaosWenKai.ttf", "ChaosWenKai-All.ttf",
}
-- 字体魔数判定: 00010000=TrueType / OTTO=CFF / true|ttcf=Apple 变体。
-- 主包不内嵌字体(包体 5.6MB -> 2.1MB), 容器里这一槽是占位说明文件,
-- 所以第 2.5 步必须先认内容 —— 不是字体就跳过, 不能报错(报错整个运行流程断在这)。
-- 字体由独立的字体投递包侧载上机(见 installer/font_pack.lua)。
local function looks_like_font(c)
  if type(c) ~= "string" or #c < 4 then return false end
  local m = c:sub(1, 4)
  return m == string.char(0, 1, 0, 0) or m == "OTTO" or m == "true" or m == "ttcf"
end
local function stage_fonts()
  -- 目录必须**无条件**先建: 字体改由投递包送上机之后, 它落盘的 /data/chaos/font
  -- 就是这里创建出来的。
  -- 注意: mkdir 不能挪到下面两个提前返回之后 —— 一起被跳过就没人建这个目录,
  -- 投递时报"打不开目标文件"。
  exec("mkdir -p " .. FONT_DIR)
  local c = read_all(FONT_RESOURCE, "rb")
  if not c then return true end                    -- 容器里没这一槽: 交给投递包
  if not looks_like_font(c) then return true end   -- 占位文件: 同上
  -- 清掉早期版本多铺出来的名字副本(约 48MB), 只留上面那 2 份
  -- 一条命令只删一个路径(NSH 的 rm 不接受多参数, 见上面语言探测处的说明)
  exec("rm -f " .. FONT_DIR .. "/MiSans-*.ttf")
  exec("rm -f " .. FONT_DIR .. "/MiSansF-*.ttf")
  exec("rm -f " .. FONT_DIR .. "/BaiJamjuree-*.ttf")
  for _, n in ipairs(FONT_NAMES) do
    local f = io.open(FONT_DIR .. "/" .. n, "wb")
    if not f then return false, "open " .. n end
  local ok = pcall(f.write, f, c); f:close()
    if not ok then return false, "write " .. n end
  end
  return true
end
-- 模块已涨到 1.1MB 以上。整份读进 Lua 字符串再整份读回校验, 峰值是文件大小的
-- 两三倍; 更新时模块本体还驻留在内存里, 这点增量足以把 Lua 堆顶爆(表现是点
-- 「运行」当场卡死)。这里改成 64KB 分块: 峰值只多一个块, 内容相同就跳过写盘。
local COPY_CHUNK = 65536
local function chunked_compare(a_path, b_path)
  local a = io.open(a_path, "rb")
  local b = io.open(b_path, "rb")
  if not a or not b then
    if a then a:close() end
    if b then b:close() end
    return nil
  end
  local ok, same = pcall(function()
    while true do
      local x, xe = a:read(COPY_CHUNK)
      local y, ye = b:read(COPY_CHUNK)
      if xe or ye then return nil end
      if x ~= y then return false end -- 第一块差异即结束，无需继续读完整文件。
      if x == nil then return true end
      cooperate()
    end
  end)
  a:close(); b:close()
  if not ok then error(same) end
  return same
end
local function stage_resource(res, dest)
  append_log("检查 " .. dest)
  exec("mkdir -p " .. DATA_DIR)
  if chunked_compare(res, dest) == true then
    append_log("内容相同，跳过写入")
    return true
  end
  local src = io.open(res, "rb"); if not src then return false, "cannot read " .. res end
  local out = io.open(dest, "wb"); if not out then src:close(); return false, "cannot open " .. dest end
  local copied = 0
  local ok, wrote, why = pcall(function()
    while true do
      local chunk, err = src:read(COPY_CHUNK)
      if err then return false, "读取失败 " .. res end
      if chunk == nil then break end
      local value = out:write(chunk)
      if not value then return false, "write failed " .. dest end
      copied = copied + #chunk
      if copied % (COPY_CHUNK * 4) == 0 then append_log("已写入 " .. copied .. " 字节") end
      cooperate()
    end
    return true
  end)
  local closed, result = pcall(out.close, out)
  src:close()
  if not ok then return false, tostring(wrote) end
  if not wrote or not closed or not result then return false, why or "write failed" end
  append_log("回读校验 " .. dest)
  cooperate()
  if chunked_compare(res, dest) ~= true then return false, "写入校验失败 " .. dest end
  append_log("校验通过 " .. copied .. " 字节")
  return true
end
-- 只读 52 字节的 ELF 头, 不把整份模块读进内存。
local function resource_is_elf(path)
  local f = io.open(path, "rb")
  if not f then return false, "unreadable" end
  local head = f:read(52) or ""
  f:close()
  -- read(52) 在真机上最多回 52 字节；测试替身会整份返回，所以按"至少 52"判。
  if #head < 52 or head:sub(1, 4) ~= string.char(127) .. "ELF" then
    return false, "invalid-elf"
  end
  return true
end

-- 可选 Link 测试资源：只有测试包带 chaos_link.bin。
-- 正式包没有此文件，部署/加载两步都直接跳过，不改变现有安装流程。
local function deploy_link_test()
  if read_all(LINK_RESOURCE) == nil then return true end
  if not resource_is_elf(LINK_RESOURCE) then return false, "连接模块无效" end
  return stage_resource(LINK_RESOURCE, LINK_PATH)
end

local function load_link_test()
  if read_all(LINK_PATH) == nil then return true end
  local link_log = DATA_DIR .. "/link-insmod.log"
  if not exec(string.format("insmod %s chaos_link > %s", quote_arg(LINK_PATH), link_log)) then
    return false, "连接模块 insmod 失败"
  end
  cooperate()
  local fh = io.open(LINK_DEVICE_PATH, "rb")
  if not fh then
    local reason = read_all(link_log, "r")
    if type(reason) == "string" and #reason > 0 then
      append_log("连接模块节点未出现: " .. reason:gsub("[\r\n]", " "))
    else
      append_log("连接模块节点未出现, 见 " .. link_log)
    end
    return false, "连接模块已加载但节点未出现"
  end
  fh:close()
  return true
end

-- 图标素材投递。主包**不内嵌图标包**: 这一槽只有本应用自己的图标
-- chaos_icon.bin(注册原生应用必用), 整份写到 /data/chaos/chaos_icon.bin。
-- 桌面图标包由独立的图标投递包侧载上机(scripts/build_icon_pack.py + installer/icon_pack.lua),
-- 与字体同一条路 —— 换一套图标不需要重刷主包, 也不会把主包撑大 2MB。
--
-- 顺带清掉早期扁平布局的残留(/data/chaos/icons/*.bin, 约 1.9MB): 那时素材直接
-- 铺在 icons/ 下; 现在每个包一个子目录(icons/<包号>/, 由投递脚本建), 通配不会误删。
local ICON_DIR = DATA_DIR .. "/icons"
local function stage_icons()
  exec("mkdir -p " .. DATA_DIR)
  exec("mkdir -p " .. ICON_DIR)
  exec("rm -f " .. ICON_DIR .. "/*.bin")
  local ok, err = stage_resource(ICON_RESOURCE, ICON_PATH)
  if not ok then return ok, err end
  ok, err = stage_resource(SETTINGS_ICON_RESOURCE, SETTINGS_ICON_PATH)
  if not ok then return ok, err end
  -- back_b.bin 是无源流沙页返回键的素材，属于可选资源：老容器/测试替身里没有它
  -- 也照常安装，只是自绘页退回系统返回键，不能因为一张装饰图让整包装不上。
  ok, err = stage_resource(BACK_RESOURCE, BACK_PATH)
  if not ok and err == "cannot read " .. BACK_RESOURCE then
    append_log("跳过返回键素材（容器未带）")
    return true
  end
  return ok, err
end

local function module_loaded()
  local fh = io.open(DEVICE_PATH, "rb")
  if not fh then return false end
  fh:close()
  return true
end

-- u32 小端打包: 逐字节压进 table 再拼, 避免一行四个取模堆在一起
local function u32le(value)
  local n = math.floor(value)
  local pieces = {}
  for _ = 1, 4 do
    pieces[#pieces + 1] = string.char(n % 0x100)
    n = math.floor(n / 0x100)
  end
  return table.concat(pieces)
end

local RC_DIR = "/data/rc.d"
local RC_SH = RC_DIR .. "/chaos.sh"
local RC_FETCH_SH = RC_DIR .. "/chaos-fetch.sh"
local BOOT_FRAME = DATA_DIR .. "/boot.bin"
local AS_LOG = DATA_DIR .. "/autostart.log"
local SUP_LOG = DATA_DIR .. "/sup-insmod.log"
local LEGACY_FLAG = DATA_DIR .. "/autostart.on"
local LEGACY_CHAOS_RC = DATA_DIR .. "/rc"
local LEGACY_RC_PATH = "/data/rc"
local LEGACY_HOP = "sh /data/chaos/rc &"
local function write_file(path, body)
  if read_all(path) == body then return true end
  local f = io.open(path, "wb")
  if not f then return false, "无法写入 " .. path end
  local ok, value = pcall(f.write, f, body)
  local closed, result = pcall(f.close, f)
  if not ok or value == false or not closed or result == false then return false, "写入失败" end
  if read_all(path) ~= body then return false, "回读核对失败" end
  return true
end

-- 已加载的模块保持原样，仅部署下次启动的模块文件。
-- 更新也走逐拍流水线: 模块的读写不能挤在一个定时器拍里, 否则 UI 循环
-- 被占住、看门狗复位, 表现同样是点「运行」卡死。
--
-- 安装器瘦身(见 docs/27 WP0): fetch/HTTPS/插件加载/settings 与系统更新入口注入
-- 都已移出默认流程; launcher.cfg / settings.cfg / system_update.cfg 仍由模块
-- 自己读取, 老用户已有的文件保持原样(不删、不改写), 故选填项目继续生效。
local send_command
local deploy_rc_script
local update_pipeline = {
  { name = "1 部署模块", body = function()
      if not resource_is_elf(SUPERVISOR_RESOURCE) then return false, "安装包模块无效" end
      return stage_resource(SUPERVISOR_RESOURCE, SUPERVISOR_PATH)
  end },
  -- 测试包在“已装 Chaos”的更新路径也要部署并当前会话加载 Link；
  -- 否则用户只会在环境检查里看到“未加载”，因为更新流程原本不碰 Link。
  { name = "1.1 部署连接模块(测试)", body = function() return deploy_link_test() end },
  { name = "2 部署启动脚本", body = function() return deploy_rc_script() end },
  { name = "2.5 加载连接模块(测试)", body = function() return load_link_test() end },
}

local function build_chaos_sh()
  local L = {}
  local function w(s) L[#L + 1] = s end
  -- 普通优先级：等系统及 launcher 就绪后再注册 Chaos。
  w("set +e")
  w("echo start > " .. AS_LOG)
  w("insmod " .. SUPERVISOR_PATH .. " chaos_sup > " .. SUP_LOG)
  w("echo insmod >> " .. AS_LOG)
  -- 插件不再由 shell 逐个 insmod：chaos_sup 启动后会扫描插件目录并加载。
  -- 旧的 32 槽 test/if 循环在这版固件上会重复执行成功/失败分支。
  w("dd if=" .. DEVICE_PATH .. " of=" .. DATA_DIR .. "/stage1.bin bs="
    .. STATUS_SIZE .. " count=1 conv=notrunc")
  w("dd if=" .. BOOT_FRAME .. " of=" .. DEVICE_PATH .. " bs=16 count=1 conv=notrunc")
  w("echo boot_cmd_sent >> " .. AS_LOG)
  w("dd if=" .. DEVICE_PATH .. " of=" .. DATA_DIR .. "/stage3.bin bs="
    .. STATUS_SIZE .. " count=1 conv=notrunc")
  w("echo done >> " .. AS_LOG)
  return table.concat(L, "\n") .. "\n"
end

local function build_boot_frame()
  return u32le(CMD_MAGIC) .. u32le(CMD_BOOT_DQ) .. u32le(0) .. u32le(0)
end

local function remove_file(path)
  if read_all(path) == nil then return true end
  exec("rm -f " .. path)
  if read_all(path) ~= nil then return false, "删除失败 " .. path end
  return true
end

local function directory_writable(path)
  local check = path .. "/.chaos-check"
  local ok, err = write_file(check, "ok")
  local cleaned, why = remove_file(check)
  if not cleaned then return false, why end
  return ok, err
end

local function rc_dir_ready()
  local ok = directory_writable(RC_DIR)
  if ok then return true end
  if directory_writable("/data") then return false, "先安装自启动管理器" end
  return false, "写不进 /data，请检查存储"
end

local function without_legacy_hop(raw)
  if type(raw) ~= "string" then return raw end
  local keep, start = {}, 1
  while start <= #raw do
    local last = raw:find("\n", start, true) or #raw
    local line = raw:sub(start, last)
    if line:gsub("[\r\n]+$", ""):gsub("[ \t]+$", "") ~= LEGACY_HOP then
      keep[#keep + 1] = line
    end
    start = last + 1
  end
  return table.concat(keep)
end

local function legacy_cleanup()
  local raw = read_all(LEGACY_RC_PATH)
  local cleaned = without_legacy_hop(raw)
  if cleaned ~= raw then
    local ok, err = write_file(LEGACY_RC_PATH, cleaned)
    if not ok then return false, err end
  end
  local ok, err = remove_file(LEGACY_FLAG)
  if not ok then return false, err end
  return remove_file(LEGACY_CHAOS_RC)
end

-- 启动脚本: 安装器只负责"把脚本放进 /data/rc.d/", 不做启用/停用/删除。
-- 启停由外部自启动管理器表盘负责(只有二进制 .face, 没有源码, 也读不到它的状态)。
-- 安全策略: 脚本存在就一律不动 —— 管理器可能把"停用"记在脚本之外, 覆盖脚本
-- 尤其是改写内容, 可能让它按新条目重新启用。只有缺失时才补。
-- 内容过期时由用户显式点"修复启动脚本", 不在安装/升级里自动覆盖。
local function write_rc_script()
  local ok, err = write_file(BOOT_FRAME, build_boot_frame())
  if not ok then return false, "boot frame 写入失败: " .. tostring(err) end
  ok, err = legacy_cleanup()
  if not ok then return false, err end
  ok, err = write_file(RC_SH, build_chaos_sh())
  if not ok then return false, "启动脚本写入失败: " .. tostring(err) end
  return true
end

-- 缺失才部署; 已存在(无论内容)都不碰, 也不碰 boot frame。
deploy_rc_script = function()
  if read_all(RC_SH) ~= nil then
    append_log("启动脚本已存在，保持原样")
    return true
  end
  local ready, why = rc_dir_ready()
  if not ready then
    -- 自启动是外部能力: 没装管理器不该让整个安装失败, 只提示。
    append_log("启动脚本未部署: " .. why)
    set_status("启动脚本未部署: " .. why, V_WARN)
    return true
  end
  local ok, err = write_rc_script()
  if not ok then return false, err end
  append_log("已部署启动脚本 /data/rc.d/chaos.sh")
  return true
end

-- 显式修复(按钮触发): 只在用户要求时重写内容。
local function repair_rc_script()
  local ready, why = rc_dir_ready()
  if not ready then return false, why end
  local ok, err = write_rc_script()
  if not ok then return false, err end
  append_log("启动脚本已重写")
  return true
end

-- 只读判定: 脚本在不在、内容是不是本版; 不读也不写管理器的启停状态。
local function rc_script_state()
  local raw = read_all(RC_SH)
  if raw == nil then return "missing" end
  if raw == build_chaos_sh() then return "deployed" end
  return "stale"
end

-- 只给"清除重置"用: 用户明确要求清空 Chaos 安装产物时才删脚本。
local function clear_boot_script()
  local ok, err = remove_file(RC_SH)
  if not ok then return false, err end
  ok, err = remove_file(BOOT_FRAME)
  if not ok then return false, err end
  -- 旧版 fetch 开机脚本是早期安装产物, 一起清掉(不是用户数据)。
  ok, err = remove_file(RC_FETCH_SH)
  if not ok then return false, err end
  return legacy_cleanup()
end

local function status_words(raw)
  if type(raw) ~= "string" or #raw ~= STATUS_SIZE then return nil end
  local words = {}
  local slot = 1
  for base = 1, STATUS_SIZE, 4 do
    local a, b, c, d = raw:byte(base, base + 3)
    words[slot] = a + b * 0x100 + c * 0x10000 + d * 0x1000000
    slot = slot + 1
  end
  return words
end

local function read_status()
  local fh = io.open(DEVICE_PATH, "rb")
  if not fh then return nil, "设备打不开" end
  local raw = fh:read(STATUS_SIZE)
  fh:close()
  local words = status_words(raw)
  if not words or #words < 8 then return nil, "状态字太短" end
  if words[1] ~= STATUS_MAGIC then return nil, "状态字不符" end
  if words[4] ~= STATUS_VERSION then
    return nil, "模块版本旧, 先重启"
  end
  -- 词位含义(见 ko 侧 fops): 11=运行态 3=写次数 43/44/45=调试字 48=步骤号
  return {
    state = words[11],
    writes = words[3],
    dbg_lookup = words[43],
    dbg_register = words[44],
    dbg_verify = words[45],
    step = words[48],
  }
end

-- ===== 环境检查(只读) =====
-- 只读 /dev/chaos、/dev/chaos_link、/data/rc.d/chaos.sh 与启动脚本写的开机日志,
-- 不写任何状态; 唯一会写的是"修复启动脚本"这个显式按钮动作。
local function chaos_text()
  local fh = io.open(DEVICE_PATH, "rb")
  if not fh then return "Chaos 模块: 未加载" end
  local raw = fh:read(STATUS_SIZE)
  fh:close()
  local words = status_words(raw)
  if not words or #words < 8 or words[1] ~= STATUS_MAGIC then
    return "Chaos 模块: 状态异常"
  end
  if words[4] ~= STATUS_VERSION then return "Chaos 模块: 版本不匹配" end
  -- 状态块 Lua 词 4 = 协议版本(0x43485302 = "CHS2"), 低位就是显示的版本号;
  -- 模块的语义版本在容器头与关于页, 状态块里没有, 不要在这里编一个。
  return "Chaos 模块: 正常 CHS" .. (words[4] % 0x100)
end

local function link_text()
  local fh = io.open(LINK_DEVICE_PATH, "rb")
  if not fh then
    if read_all(LINK_PATH) ~= nil then return "连接模块: 已部署未加载" end
    return "连接模块: 未加载"
  end
  local raw = fh:read(STATUS_SIZE)
  fh:close()
  local words = status_words(raw)
  -- CLNK magic; 状态块字段见 supervisor/link/link_status.h。
  if not words or #words < 9 or words[1] ~= 0x4B4E4C43 then
    return "连接模块: 已加载(状态异常)"
  end
  local bt = words[5]  -- offset 0x10 bt_state
  local err = words[6] -- offset 0x14 last_error
  local bt_text = ({ [0] = "未启动", [1] = "创建中", [2] = "正常", [3] = "失败", [4] = "不支持" })[bt] or tostring(bt)
  if bt == 3 then return "连接模块: BT " .. bt_text .. " (" .. tostring(err) .. ")" end
  return "连接模块: BT " .. bt_text
end

-- 启动脚本自己往 autostart.log 写 start/insmod/boot_cmd_sent/done;
-- 最后一行的落点就是"上次启动"的结果。只读, 没有日志就如实说无记录。
local function last_boot_text()
  local raw = read_all(AS_LOG, "r")
  if type(raw) ~= "string" or #raw == 0 then return "上次启动: 无记录" end
  if raw:find("done", 1, true) then return "上次启动: 成功" end
  if raw:find("insmod", 1, true) then return "上次启动: 加载后中断" end
  return "上次启动: 未完成"
end

local function rc_script_text()
  local state = rc_script_state()
  if state == "deployed" then return "启动脚本: 已部署，开关在管理器" end
  if state == "stale" then return "启动脚本: 内容过期，开关在管理器" end
  return "启动脚本: 缺失，开关在管理器"
end

local function check_text()
  return table.concat({ chaos_text(), link_text(), rc_script_text(), last_boot_text() }, "\n")
end

-- 命令帧: magic | cmd | arg0 | arg1(默认 0)，与 chaos_sup 的 fops 写入口对齐
send_command = function(arg0, arg1)
  local frame = u32le(CMD_MAGIC) .. u32le(CMD_INSTALL) .. u32le(arg0) .. u32le(arg1 or 0)
  local fh = io.open(DEVICE_PATH, "wb")
  if not fh then return false, "设备打不开" end
  local wrote, werr = pcall(fh.write, fh, frame)
  local closed = pcall(fh.close, fh)
  if not wrote or not closed then return false, "写入失败" end
  return true
end

local function install_step(arg0)
  local sent, err = send_command(arg0)
  if not sent then return false, err end
  local st, err2 = read_status()
  if not st then return false, err2 end
  if st.state ~= STATE_ACTIVE then
    return false, string.format("state=%d", st.state)
  end
  -- DBG 字含义(ko 侧 fops): lookup 结果 / register_app 返回值 / lookup 复核结果
  return true, string.format("d0=%X d1=%X d2=%X st=%d",
      st.dbg_lookup or 0, st.dbg_register or 0, st.dbg_verify or 0, st.step or -1)
end

-- 安装流水线: 每步一个 timer 拍(步骤之间让 miwear 的事件循环转一圈)。
-- 安装器只做: 部署模块/图标/字体占位、部署启动脚本(缺失时)、当前会话加载、
-- 注册桌面入口、体检、修复、回退、清除。自启动开关在自启动管理器。
-- fetch/HTTPS 部署、原生插件加载、settings/系统更新入口注入都移出了默认流程
-- (见 docs/27 WP0); 已有配置文件和已装模块保持原样, 不在这里删。
local pipeline = {
  { name = "1 部署模块",     body = function() return stage_resource(SUPERVISOR_RESOURCE, SUPERVISOR_PATH) end },
  { name = "1.1 部署连接模块(测试)", body = function() return deploy_link_test() end },
  { name = "1.2 部署启动脚本", body = function() return deploy_rc_script() end },
  { name = "2 部署应用图标", body = stage_icons },
  { name = "2.5 部署字体",   body = stage_fonts },
  { name = "3 检查旧模块", body = function()
      if module_loaded() then return false, "旧模块还在, 请重启" end
      return true
  end },
  { name = "4 加载Chaos本体", body = function()
      if not exec(string.format("insmod %s chaos_sup > %s", quote_arg(SUPERVISOR_PATH), SUP_LOG)) then
        return false, "Chaos insmod 失败"
      end
      return true
  end },
  { name = "4.05 加载连接模块(测试)", body = function() return load_link_test() end },
  { name = "4.1 检查设备", body = function()
      if not module_loaded() then return false, "/dev/chaos 不存在" end
      return true
  end },
  { name = "4.2 设置语言", body = function()
      -- 一个语言属性都没读到 => 无法判断, 按中文装
      if not lang_seen then
        set_status("语言: 未知, 按中文装", V_WARN)
        return install_step(0x18)
      end
      if lang_zh then
        set_status("语言: 中文", V_OK)
        return install_step(0x18)
      end
      set_status("语言: 英文", V_OK)
      return install_step(0x19)
  end },
  { name = "5 恢复占位", body = function() return install_step(0x0A) end },
  { name = "6 注册应用", body = function() return install_step(0x13) end },
  { name = "6.5 通知系统", body = function()
      -- 直接走固件自己的 notify 完整链(0x0CA81D18 注册表查询
      -- + 0x0CA81FB9 notify_installed), 实测这一条必成。
      -- 根因: 手动复刻这条链绕开了固件, 只能靠 0x3F 等 launcher 订阅就绪, 那是缓解不是修好。
      return install_step(0x43)
  end },
  { name = "7 发布应用", body = function() return install_step(1) end },
  { name = "8 INSTALL arg0=2 (launcher entries)", body = function() return install_step(2) end },
}

local active_step
local selected_pipeline
local active_index = 1
local function stop_runner(timer, ok, message)
  timer:delete()
  if runner == timer then runner = nil end
  active_step = nil
  set_status(message, ok and V_OK or V_ERR)
end

local function run_next_step(timer)
  local item = selected_pipeline[active_index]
  if not item then
    if runner_mode == "update" then
      stop_runner(timer, true, "模块已更新，请重启")
    else
      install_step(0x22)
      local final_status = read_status()
      local verify = final_status and final_status.dbg_verify or 0
      if verify == 0 or verify == 0xFFFFFFFF then
        stop_runner(timer, false, "运行完成, 但注册未生效")
      else
        stop_runner(timer, true, "运行完成")
      end
    end
    return
  end
  if not active_step then
    set_status(item.name)
    active_step = coroutine.create(item.body)
    return -- 先给状态文字一帧绘制机会，再执行该步骤。
  end
  local ok, result, why = coroutine.resume(active_step)
  if not ok then stop_runner(timer, false, "失败: " .. tostring(result)); return end
  if coroutine.status(active_step) ~= "dead" then return end
  active_step = nil
  if result == false then stop_runner(timer, false, "失败: " .. tostring(why)); return end
  if result ~= "retry" then active_index = active_index + 1 end
end

local function start_runner(mode)
  if runner then return false, "正在运行" end
  runner_mode = mode == true and "update" or "install"
  selected_pipeline = runner_mode == "update" and update_pipeline or pipeline
  active_index = 1; active_step = nil
  set_status("正在准备，请稍候", V_ACC)
  local timer = lvgl.Timer {
    period = 20, repeat_count = -1, paused = true,
    cb = function(t)
      local ok, message = pcall(run_next_step, t)
      if not ok then stop_runner(t, false, "运行失败: " .. tostring(message)) end
    end,
  }
  if not timer then return false, "cannot create timer" end
  runner = timer
  timer:resume() -- 不 ready：确保先绘制点击反馈，再处理文件。
  return true
end


-- ===== 界面(页面底 / 卡片 / 按钮 三级层次) =====
-- 定位与居中一律用 align 表(对象相对父居中), 且 Label **不设 w/x/y** —— 让它按文字
-- 自适应宽度, 再整体居中, 这才是视觉居中。
-- 重要: 不要用 "x/w + text_align" 那套写法 —— 实测表现是文字左对齐、整体不居中,
-- 也就是这两个属性在真机上没生效, 居中只有 align 表这一条有证据的路。
local SCR_W = lvgl.HOR_RES()
local SCR_H = lvgl.VER_RES()

local root = lvgl.Object(nil, {
  w = SCR_W, h = SCR_H,
  outline_width = 0, border_width = 0, pad_all = 0,
  bg_opa = lvgl.OPA(100), bg_color = V_DEEP,
})
-- 重要(实测): LVGL 对象默认带 SCROLLABLE, 会把手势吃掉 —— 表现就是
-- **长按表盘进不了表盘选择页**(主包与投递包都一样)。凡是本脚本创建的容器对象,
-- 一律清掉 SCROLLABLE; 需要点击的再单独加 CLICKABLE。
root:clear_flag(lvgl.FLAG.SCROLLABLE)
-- 只清 SCROLLABLE **不够**(清完长按仍然进不了表盘选择页) —— 还要 add_flag(EVENT_BUBBLE)。
-- EVENT_BUBBLE 让触摸事件**冒泡给父层**(固件的表盘容器), 系统的长按手势才收得到;
-- 固件自带表盘用的也是 CLICKABLE + EVENT_BUBBLE 这两句。
-- root 自己也加 CLICKABLE: 空白处按下时得有个接收者, 否则事件无处可冒。
root:add_flag(lvgl.FLAG.CLICKABLE)
root:add_flag(lvgl.FLAG.EVENT_BUBBLE)

-- 重要: 这两个满屏层要带上与 root 同一组清零。主题给普通对象默认画 1px 边框, 而边框画在
-- 对象自己的坐标之内、纯色底让给它一圈 —— 满屏层不做这件事时, 屏幕四条边显出一圈比页底更
-- 暗的窄带, 看着就是"纯色背景没铺到边"。outline(描边画在对象之外)同理要关掉。
local OFF_Y = 3000
local main_view = lvgl.Object(root, {
  w = SCR_W, h = SCR_H, outline_width = 0, border_width = 0, pad_all = 0,
  bg_opa = lvgl.OPA(100), bg_color = V_DEEP,
  align = { type = lvgl.ALIGN.CENTER, x_ofs = 0, y_ofs = 0 },
})
local as_view = lvgl.Object(root, {
  w = SCR_W, h = SCR_H, outline_width = 0, border_width = 0, pad_all = 0,
  bg_opa = lvgl.OPA(100), bg_color = V_DEEP,
  align = { type = lvgl.ALIGN.CENTER, x_ofs = 0, y_ofs = OFF_Y },
})
local log_view = lvgl.Object(root, {
  w = SCR_W, h = SCR_H, outline_width = 0, border_width = 0, pad_all = 0,
  bg_opa = lvgl.OPA(100), bg_color = V_DEEP,
  align = { type = lvgl.ALIGN.CENTER, x_ofs = 0, y_ofs = OFF_Y },
})
local views = { main_view, as_view, log_view }
for i = 1, #views do
  views[i]:clear_flag(lvgl.FLAG.SCROLLABLE)
  views[i]:add_flag(lvgl.FLAG.CLICKABLE)
  views[i]:add_flag(lvgl.FLAG.EVENT_BUBBLE)
end
local function view_show(name)
  local top = name == "as" and as_view or name == "log" and log_view or main_view
  for _, view in ipairs(views) do
    view:set { align = { type = lvgl.ALIGN.CENTER, x_ofs = 0, y_ofs = view == top and 0 or OFF_Y } }
  end
  log_visible = name == "log"
  if log_visible then refresh_log() end
end

local as_label
as_set = function(text, color, logged)
  if not logged then append_log(text) end
  if as_label then as_label:set { text = fit_status(text), text_color = color or V_TXT2 } end
end

-- 标题保持一个固定短串: 版本号在「关于」页与容器头里, 界面标题不重复一遍。
lvgl.Label(main_view, {
  text = "Chaos 安装器",
  text_color = V_TXT,
  text_font = lvgl.Font(F_BODY, 32),
  align = { type = lvgl.ALIGN.CENTER, x_ofs = 0, y_ofs = -212 },
})

local card = lvgl.Object(main_view, {
  w = SCR_W - 32, h = 68,
  bg_opa = lvgl.OPA(100), bg_color = V_MID,
  border_width = 1, border_color = V_LINE2,
  radius = V_R, pad_all = 0,
  align = { type = lvgl.ALIGN.CENTER, x_ofs = 0, y_ofs = -150 },
})
card:clear_flag(lvgl.FLAG.SCROLLABLE)
card:add_flag(lvgl.FLAG.EVENT_BUBBLE)
status_label = lvgl.Label(card, {
  text = "准备就绪",
  text_color = V_TXT2,
  text_font = lvgl.Font(F_BODY, 22),
  align = { type = lvgl.ALIGN.CENTER, x_ofs = 0, y_ofs = 0 },
})

local BUTTON_STYLES = {
  primary = { bg = V_ACC_BG, line = V_ACC_BG, fg = V_TXT,  opa = 100, bw = 1 },
  danger  = { bg = V_ERR,    line = V_ERR,    fg = V_ERR,  opa = 15,  bw = 0 },
  ghost   = { bg = V_DEEP,   line = V_LINE2,  fg = V_TXT2, opa = 100, bw = 1 },
}

local function make_button(parent, text, y_ofs, kind, on_clicked, height)
  local style = BUTTON_STYLES[kind] or BUTTON_STYLES.ghost
  local b = lvgl.Object(parent, {
    w = SCR_W - 32, h = height or 64,
    bg_opa = lvgl.OPA(style.opa),
    bg_color = style.bg,
    border_width = style.bw,
    border_color = style.line,
    radius = V_R, pad_all = 0,
    align = { type = lvgl.ALIGN.CENTER, x_ofs = 0, y_ofs = y_ofs },
  })
  b:clear_flag(lvgl.FLAG.SCROLLABLE)
  b:add_flag(lvgl.FLAG.CLICKABLE)
  b:add_flag(lvgl.FLAG.EVENT_BUBBLE)
  local button_label = lvgl.Label(b, {
    text = text,
    text_color = style.fg,
    text_font = lvgl.Font(F_BODY, 24),
    align = { type = lvgl.ALIGN.CENTER, x_ofs = 0, y_ofs = 0 },
  })
  b:onClicked(function() local ok, msg = pcall(on_clicked); if not ok then set_status("错误: " .. tostring(msg), V_ERR) end end)
  return b, button_label
end

-- 环境检查页: 只读体检 + 一个显式的"修复启动脚本"。
-- 自启动启停不在这里: 安装器只部署脚本, 开关在自启动管理器(外部表盘)。
local check_label
check_refresh = function(logged)
  if check_label then check_label:set { text = check_text(), text_color = V_TXT2 } end
  if logged then append_log("环境检查: " .. rc_script_text()) end
end
local run_button
detect_language()

run_button = make_button(main_view, "运行", -76, "primary", function()
  set_status("正在准备，请稍候", V_ACC)
  if runner then set_status("正在运行"); return end
  if module_loaded() then
    set_status("正在更新模块")
    local started, err = start_runner(true)
    if not started then set_status("更新失败: " .. tostring(err), V_ERR) end
    return
  end
  if started_once then set_status("每次开机只能运行一次", V_WARN); return end
  started_once = true
  local started, err = start_runner()
  if not started then set_status("运行失败: " .. tostring(err), V_ERR) end
end, 56)

-- 重启按钮: 点一次进入 3 秒倒计时, 倒计时结束再 reboot; 运行中禁止重启。
local restart_btn, restart_lbl
local reboot_timer = nil
restart_btn, restart_lbl = make_button(main_view, "重启", 116, "ghost", function()
  if reboot_timer then return end
  if runner then set_status("运行中, 请等待", V_WARN); return end
  local left = 3
  restart_btn:clear_flag(lvgl.FLAG.CLICKABLE)
  restart_lbl:set { text = "重启 " .. left }
  set_status("3 秒后重启", V_WARN)
  reboot_timer = lvgl.Timer {
    period = 1000, repeat_count = -1, paused = true,
    cb = function(t)
      left = left - 1
      if left > 0 then
        restart_lbl:set { text = "重启 " .. left }
        set_status(left .. " 秒后重启", V_WARN)
        return
      end
      t:delete()
      reboot_timer = nil
      if not exec("reboot") then
        restart_btn:add_flag(lvgl.FLAG.CLICKABLE)
        restart_lbl:set { text = "重启" }
        set_status("重启失败, 请手动重启", V_ERR)
      end
    end,
  }
  if not reboot_timer then
    restart_btn:add_flag(lvgl.FLAG.CLICKABLE)
    restart_lbl:set { text = "重启" }
    set_status("定时器创建失败", V_ERR)
    return
  end
  reboot_timer:resume()
end, 56)

make_button(main_view, "环境检查", -12, "ghost", function()
  if runner then set_status("运行中, 请等待", V_WARN); return end
  check_refresh(true)
  as_set("只读检查，不写状态", V_TXT2)
  view_show("as")
end, 56)

make_button(main_view, "清除重置", 180, "danger", function()
  if runner then set_status("运行中, 请等待", V_WARN); return end
  if not wipe_armed then wipe_armed = true; set_status("再按一次以确认清除", V_WARN); return end
  wipe_armed = false
  local ok, err = clear_boot_script()
  if not ok then set_status(tostring(err), V_ERR); return end
  exec("rm -rf " .. DATA_DIR)
  set_status("已清除, 重启后重新运行", V_OK)
end, 56)

lvgl.Label(as_view, {
  text = "环境检查",
  text_color = V_TXT,
  text_font = lvgl.Font(F_BODY, 32),
  align = { type = lvgl.ALIGN.CENTER, x_ofs = 0, y_ofs = -212 },
})
as_label = lvgl.Label(as_view, {
  text = "",
  text_color = V_TXT2,
  text_font = lvgl.Font(F_BODY, 22),
  align = { type = lvgl.ALIGN.CENTER, x_ofs = 0, y_ofs = -164 },
})
-- 四行体检结果: Chaos 模块 / 连接模块 / 启动脚本 / 上次启动。只读。
check_label = lvgl.Label(as_view, {
  text = "",
  text_color = V_TXT2,
  text_font = lvgl.Font(F_BODY, 20),
  align = { type = lvgl.ALIGN.CENTER, x_ofs = 0, y_ofs = -60 },
})

-- 唯一的写动作: 脚本内容过期时由用户显式修复; 安装/升级不会自动覆盖。
make_button(as_view, "修复启动脚本", 96, "ghost", function()
  if runner then as_set("正在运行, 请等待", V_WARN); return end
  local ok, err = repair_rc_script()
  if not ok then
    as_set("修复失败: " .. tostring(err), V_ERR)
    check_refresh()
    return
  end
  as_set("启动脚本已重写", V_OK)
  check_refresh()
end, 48)

check_refresh()

make_button(as_view, "< 返回", 184, "ghost", function()
  as_set(rc_script_text(), V_TXT2)
  view_show("main")
end, 56)

-- 独立日志页：安装继续运行时也可翻页查看，不创建闪存日志文件。
make_button(main_view, "安装日志", 52, "ghost", function()
  log_page = math.max(1, math.ceil(#log_lines / LOG_ROWS))
  view_show("log")
end, 56)
log_title = lvgl.Label(log_view, {
  text = "安装日志", text_color = V_TXT, text_font = lvgl.Font(F_BODY, 28),
  align = { type = lvgl.ALIGN.CENTER, x_ofs = 0, y_ofs = -212 },
})
log_label = lvgl.Label(log_view, {
  text = "暂无日志", text_color = V_TXT2, text_font = lvgl.Font(F_BODY, 20),
  align = { type = lvgl.ALIGN.CENTER, x_ofs = 0, y_ofs = -56 },
})
make_button(log_view, "上一页", 88, "ghost", function() log_page = log_page - 1; refresh_log() end, 44)
make_button(log_view, "下一页", 140, "ghost", function() log_page = log_page + 1; refresh_log() end, 44)
make_button(log_view, "< 返回", 192, "ghost", function() view_show("main") end, 44)

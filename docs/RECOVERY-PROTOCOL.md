# 恢复协议 v1（Link Recovery Protocol）

> 状态：**协议冻结稿，供 L-04/L-05 实现；未写真机代码，未验证。**
> 范围：`docs/27-落地实施计划.md` §4（L-04/L-05）、§1.5；`docs/28-多设备与固件升级策略.md` §3。
> 关联 ABI：`supervisor/link/link_status.h`（192 B，17 字段）。
> 本稿只新增文档与 host 测试，**未修改** `supervisor/src/`、`installer/chaos_installer.lua`、`tools/build.py`。

## 0. 结论与边界

1. **复用 CCN1 帧**，不新造载波。恢复通道是 Link 自己的 CCN1 会话：帧格式、CRC、16 B 头完全沿用 `supervisor/bridge/chaos_connect.c`。
2. **新增恢复 opcode 只占 `0x74..0x7F`**。`0x70..0x73` 已被 `chaos_files.c` 的设置类命令占用（`supervisor/bridge/chaos_files.c:977`），不能复用。实际可用 12 个，v1 用 9 个，`0x7D..0x7F` 保留。
3. 恢复包 = **128 B 定长头 + 文件表 + payload**。v1 **只做包哈希 + 目标校验**；签名只预留字段，遇到签名标志必须拒绝，不能“假装验过”。
4. A/B 是**文件级**的：`/data/chaos/boot/a|b` 各放一套 `chaos_link.ko`/`sup.ko`/`manifest`/`ready`，启动 guard 选槽后加载。`current/next/last_result/last_good/attempts` 是选择器状态。
5. guard 只用 `getprop` / `/etc/build.prop` / boot 目录，不依赖任何 Chaos 固件地址；不匹配写 `compat.status` 并退出 0，绝不加载旧模块。

**明确不做（v1）**：签名验证、压缩包、断点续传、运行中 `rmmod`、任意 `.ko` 恢复、远程擦除、多设备资源包。恢复包只允许恢复**已知稳定版本的两个模块**。

---

## 1. CCN1 复用方式

### 1.1 帧格式（与 `chaos_connect.c` 逐字节一致）

| 偏移 | 长度 | 字段 | 值/说明 |
|---|---|---|---|
| 0x00 | 4 | magic | ASCII `CCN1`（字节 `43 43 4E 31`），不是 u32 |
| 0x04 | 1 | version | `1` |
| 0x05 | 1 | flags | 0=请求；1=`CC_RESPONSE`；2=`CC_EVENT` |
| 0x06 | 1 | op | 见 §2 |
| 0x07 | 1 | status | 0=OK；其余见 §7 |
| 0x08 | 2 | req | 请求序号，小端；应答原样回显；0 保留给事件 |
| 0x0A | 2 | len | payload 长度，小端 |
| 0x0C | 4 | crc32 | 对 `header[0..12) + payload` 计算，IEEE 反射，初值 `0xFFFFFFFF`，结果再异或 `0xFFFFFFFF` |
| 0x10 | len | payload | 最大 `CC_MAX_PAYLOAD` |

硬限制（沿用 `chaos_connect.h`）：

- `CC_HEADER = 16`，`CC_CHUNK = 2048`，`CC_MAX_PAYLOAD = 2304`，`CC_MAX_FRAME = 2320`，`CC_WINDOW = 8`。
- 收到 `n != 16 + len`、`version != 1`、`flags > 2`、CRC 不符，一律丢弃，不回错误帧（避免放大攻击面）。
- 恢复通道的所有多字节字段**小端**。

### 1.2 会话与幂等

- **会话 ID 由客户端生成**（`u32`，非 0），写在 BEGIN/WRITE/COMMIT/APPLY/ABORT payload 开头。Link 只允许一个活动会话；第二个 BEGIN 返回 `BUSY`。
- 同一 `session_id` 的 BEGIN/WRITE/COMMIT/APPLY 是幂等的：重复 BEGIN 返回同一进度；重复 WRITE 同 offset 同数据直接 ACK；重复 COMMIT 返回已提交；重复 APPLY 返回 `pending_reboot`。
- `req` 只用于请求/应答配对，不承担幂等语义。
- 断连后 v1 **不续传**：客户端必须 ABORT（或等 120 s 超时）后重新 BEGIN。`INFO.session_id` 可判断是否有残留会话。

### 1.3 载波与 owner

- 恢复会话必须落在 **Link 的 SCN19/CCN1 载波**上，不能走 sup 的 bridge 会话。
- 同一时刻只能有一个 BT owner（见 `docs/LINK-SPIKE.md` §3.2）。迁移期规则：
  - link 提供恢复通道时，sup bridge 必须关闭；
  - 若 sup bridge 已占用 SCN19，link 的 `caps` 不置 `BT`，App 走“安装器兜底”，不假装可恢复。
- `HELLO` 返回的 caps 是**能力事实**，不是计划；没实现就不置位。

---

## 2. Opcode 分配

### 2.1 冲突说明（必须先拍板）

任务原话是“0x70..0x7F”。实际 `chaos_files.c` 已把 `0x70..0x73` 用作设置读写/结果查询：

```c
/* supervisor/bridge/chaos_files.c:977 */
if(op>=0x70&&op<=0x73){ ... chaos_control_submit ... }
```

这些 op 与恢复 op 在**同一个 CCN1 分发器、同一 op 字节**上，不能共存。`ChaosConnect/lib/protocol/ops.dart` 目前没有列出这四个常量，但设备侧已经在用，不能当未占用。

因此 v1 冻结为：

| opcode | 名称 | v1 | 说明 |
|---|---|---|---|
| 0x70..0x73 | 设置类（既有） | 不动 | 不属于恢复协议 |
| **0x74** | `RECOVERY_HELLO` | 必须 | 确认对端是 link 恢复通道 + 能力协商 |
| **0x75** | `RECOVERY_INFO` | 必须 | 读恢复状态/槽位/错误，不改变状态 |
| **0x76** | `RECOVERY_BEGIN` | 必须 | 提交包头+文件表，创建 staging |
| **0x77** | `RECOVERY_WRITE` | 必须 | 写 payload 分片 |
| **0x78** | `RECOVERY_COMMIT` | 必须 | 校验哈希/目标，落盘到非当前槽 |
| **0x79** | `RECOVERY_APPLY` | 必须 | 写 `next`，进入 `pending_reboot` |
| **0x7A** | `RECOVERY_ABORT` | 必须 | 取消会话/清理 staging |
| **0x7B** | `RECOVERY_REBOOT` | 必须 | 应答后重启；只在 APPLY 成功后允许 |
| **0x7C** | `RECOVERY_LOG` | 可选 | 拉取最近日志，诊断用 |
| 0x7D..0x7F | 保留 | — | 不得占用；留给签名/多设备 |

> 拍板点 D1：确认把恢复块定为 `0x74..0x7F`，还是把既有设置命令迁走。**在确认前，实现不得占用 `0x70..0x73`。**

### 2.2 通用应答

- 成功：`flags=1, op=请求 op, status=0, req=请求 req`，payload 按各 op 定义。
- 失败：`flags=1, op=请求 op, status=错误码（§7）, req=请求 req`，payload 为空；诊断细节进 `RECOVERY_LOG`，不回敏感路径。
- `RECOVERY_LOG`/进度事件可用 `flags=2`（`CC_EVENT`），`req=0`；客户端必须能忽略未知事件。

---

## 3. 请求/应答字段

### 3.1 HELLO（0x74）

请求（8 B）：

| 偏移 | 长度 | 字段 | 值 |
|---|---|---|---|
| 0x00 | 4 | magic | ASCII `CRH1` |
| 0x04 | 2 | client_proto | 客户端恢复协议版本，v1=1 |
| 0x06 | 2 | client_caps | 客户端能力位，未知置 0 |

应答（16 B）：

| 偏移 | 长度 | 字段 | 说明 |
|---|---|---|---|
| 0x00 | 4 | magic | `CRH1` |
| 0x04 | 2 | proto | 取双方较小值；不支持则 `UNSUPPORTED` |
| 0x06 | 2 | link_proto | Link 当前协议版本 |
| 0x08 | 4 | caps | Link 能力位，见 §3.10 |
| 0x0C | 2 | max_chunk | v1=2048 |
| 0x0E | 1 | state | 状态机当前状态（§6） |
| 0x0F | 1 | slot | 当前槽：0=A，1=B，0xFF=未知/未接选择器 |

HELLO 不改状态；用于区分“link 恢复通道”和 sup 的普通 HELLO（0x01）。

### 3.2 INFO（0x75）

请求：空（len=0）。

应答（80 B）：

| 偏移 | 长度 | 字段 | 说明 |
|---|---|---|---|
| 0x00 | 4 | magic | ASCII `CRI1` |
| 0x04 | 2 | struct_size | 80 |
| 0x06 | 2 | proto | 1 |
| 0x08 | 1 | state | §6 |
| 0x09 | 1 | recovery | `link_status.recovery` 粗粒度值 |
| 0x0A | 1 | slot | 当前槽 0/1/0xFF |
| 0x0B | 1 | pending_slot | 待切换槽 0/1/0xFF |
| 0x0C | 4 | caps | §3.10 |
| 0x10 | 4 | last_error | 负数 errno 风格；0=无 |
| 0x14 | 4 | session_id | 0=无活动会话 |
| 0x18 | 4 | received_bytes | 本次会话已收 payload 字节 |
| 0x1C | 4 | expected_bytes | 本次会话预期 payload 字节 |
| 0x20 | 16 | firmware | ASCII，NUL 填充，如 `3.101.043` |
| 0x30 | 24 | target_id | ASCII，NUL 填充，如 `10p-3.101.043` |
| 0x48 | 8 | reserved | 0 |

### 3.3 BEGIN（0x76）

payload：

```text
u32 session_id
128 B package_header
N * 80 B file_entry        （N = header.file_table_count）
```

- 总长 = `4 + 128 + 80*N`，必须 ≤ 2304；N 上限 16，v1 实际只允许 2。
- Link 先校验包头（magic/version/header_size/CRC/flags/长度/目标），再校验文件表。
- 校验通过后创建 `/data/chaos/boot/staging/<session>/payload.bin`，返回：

应答（8 B）：

| 偏移 | 长度 | 字段 |
|---|---|---|
| 0x00 | 4 | session_id |
| 0x04 | 2 | max_chunk（2048） |
| 0x06 | 1 | result（0=接受） |
| 0x07 | 1 | reserved |

失败时不创建会话；已存在会话返回 `BUSY`。空间检查：至少 `2 * payload_length + 256 KiB` 余量（staging + 目标槽临时文件），不够返回 `NO_SPACE`。

### 3.4 WRITE（0x77）

payload：

| 偏移 | 长度 | 字段 |
|---|---|---|
| 0x00 | 4 | session_id |
| 0x04 | 4 | offset（相对 payload 起点） |
| 0x08 | 1..2048 | data |

- 长度 = `8 + data_len`，最大 2056。
- `offset + data_len <= payload_length`，且 `offset == received_bytes`（v1 只允许顺序写；乱序返回 `SEQUENCE`）。
- 写入后 `received_bytes += data_len`，更新 `link_status.received_bytes`。
- 应答：空 payload，`status=0`。重复同 offset 同长度同数据幂等 ACK；数据不同返回 `SEQUENCE`。

### 3.5 COMMIT（0x78）

payload（4 B）：`u32 session_id`。

Link 行为：

1. 校验 `received_bytes == payload_length`；
2. 流式计算 payload 的 SHA-256，与包头 `payload_sha256` 比对；
3. 再次校验 device/firmware/target_id 与当前固件一致；
4. 选目标槽（非当前槽；`ab_slot=0xFF` 时自动选另一槽；显式槽等于当前槽返回 `SLOT`）；
5. 按文件表把 payload 切片写入 `staging/slot/`，逐文件校验 SHA-256；写 `manifest`、`ready`；
6. fsync 文件与目录；
7. 进入 `committed`。

应答（8 B）：

| 偏移 | 长度 | 字段 |
|---|---|---|
| 0x00 | 4 | session_id |
| 0x04 | 1 | slot（0=A，1=B） |
| 0x05 | 1 | result（0=已提交） |
| 0x06 | 2 | reserved |

任一步失败 → `failed`，清理 staging 的目标槽临时目录，保留错误码；不触碰 `current`/`next`。

### 3.6 APPLY（0x79）

payload（8 B）：

| 偏移 | 长度 | 字段 |
|---|---|---|
| 0x00 | 4 | session_id |
| 0x04 | 4 | flags：bit0=REBOOT_NOW，其余 0 |

- 只允许在 `committed` 状态调用；否则 `STATE`/`NOT_APPLIED`。
- Link 写 `next=<slot>`、`last_result=status=committed slot=...`，fsync，进入 `pending_reboot`。
- `REBOOT_NOW=1` 时，先发应答，再延迟 ≥500 ms 调固件 reboot；客户端不能把“没收到应答”当成未执行，重连后读 INFO/last_result。
- 应答（8 B）：`session_id u32 + selected_slot u8 + result u8 + reserved u16`。

### 3.7 ABORT（0x7A）

payload（4 B）：`u32 session_id`。

- `idle/uploading/committed`：清理 staging，回 `idle`。
- `pending_reboot`：允许撤销——删除 `next`、删除目标槽 `ready`（保留旧 `current`），回 `idle`。
- `trying/healthy/rolled_back/failed`：只清会话，不改选择器。
- 应答空 payload，`status=0`；无此会话返回 `SESSION`。

### 3.8 REBOOT（0x7B）

payload（8 B）：

| 偏移 | 长度 | 字段 |
|---|---|---|
| 0x00 | 4 | magic：ASCII `CRB1` |
| 0x04 | 2 | delay_ms（0..5000） |
| 0x06 | 2 | flags（0） |

- 只允许 `pending_reboot`（APPLY 成功）或显式 `healthy` 下由用户确认后的维护重启；其他状态返回 `REBOOT_DENIED`。
- 应答（4 B）：`u32 accepted=1`，先发后重启。
- 客户端发一次后必须断开等待，**禁止自动重发**。

### 3.9 LOG（0x7C）

请求（8 B）：`u32 since_seq + u16 max_bytes + u16 reserved`。
应答：`u32 seq + UTF-8 text`，`max_bytes` 上限 512。
Link 维护 8 KiB 环形日志；只记录状态迁移、错误码、槽位、字节数，不记录文件内容/路径以外的敏感信息。

### 3.10 能力位（caps）

| 位 | 名称 | v1 |
|---|---|---|
| 0x0001 | `RECOVERY_V1` | 实现后置位 |
| 0x0002 | `A_B` | 两槽可写/可选时置位 |
| 0x0004 | `REBOOT` | 可重启时置位 |
| 0x0008 | `LOG` | 有日志环时置位 |
| 0x0010 | `INFO` | 恒置位 |
| 0x0020 | `SIGNED_PKG` | **不置位**（v1 未实现） |
| 0x0040 | `POWER_LOSS_SAFE` | **不置位**（未验证断电） |
| 0x0080 | `ROLLBACK` | guard/选择器可用时置位 |

---

## 4. 恢复包格式

### 4.1 总体

```text
+----------------------+ 0
| 128 B package header |
+----------------------+ 128
| file table (N*80)    |      N<=16, v1 N=2
+----------------------+ payload_offset（4 字节对齐）
| payload bytes        |      payload_length
+----------------------+ total_size
```

- 文件字节是 payload 的切片；`file_offset` 相对 payload 起点。
- v1 文件表只允许两项且必须都存在：`chaos_link.ko`、`sup.ko`；根目录，无子目录，无重复。
- 单包上限 **8 MiB**（v1）；`total_size` 必须等于 `payload_offset + payload_length`（v1 无签名）。
- 所有字段小端。

### 4.2 包头（128 B，权威布局）

```text
# BEGIN RECOVERY-PKG-LAYOUT
0x00 4 magic
0x04 2 version
0x06 2 header_size
0x08 4 flags
0x0C 4 header_crc32
0x10 8 device
0x18 16 firmware
0x28 24 target_id
0x40 4 payload_offset
0x44 4 payload_length
0x48 32 payload_sha256
0x68 4 signature_offset
0x6C 2 signature_length
0x6E 1 ab_slot
0x6F 1 slot_policy
0x70 4 file_table_offset
0x74 2 file_table_count
0x76 2 file_entry_size
0x78 4 total_size
0x7C 4 reserved
# END RECOVERY-PKG-LAYOUT
```

| 字段 | 规则 |
|---|---|
| `magic` | 字节 `43 52 50 31`（ASCII `CRP1`），按小端读作 `0x31505243` |
| `version` | 1 |
| `header_size` | 128；必须等于常量，不等直接拒绝 |
| `flags` | bit0=`HAS_SIGNATURE`（v1 必须 0）；bit1=`COMPRESSED`（必须 0）；bit2=`A_B_REQUIRED`（v1 必须 1）；其余必须 0 |
| `header_crc32` | CRC32(header[0x00..0x0C) + header[0x10..0x80))，计算时本字段视为 0 |
| `device` | ASCII，NUL 填充，如 `10p`；必须与期望设备一致 |
| `firmware` | ASCII，NUL 填充，如 `3.101.043`；必须与当前固件版本精确一致 |
| `target_id` | ASCII，NUL 填充，如 `10p-3.101.043`；必须与期望目标一致 |
| `payload_offset` | ≥ `128 + 80*N`，且 4 字节对齐 |
| `payload_length` | 1..8 MiB；`payload_offset + payload_length <= total_size` |
| `payload_sha256` | 对整个 payload 的 SHA-256；v1 必填，全零视为非法 |
| `signature_offset` | v1 必须 0；有签名时指向签名块 |
| `signature_length` | v1 必须 0；签名块长度上限 512 |
| `ab_slot` | 0=A，1=B，0xFF=自动选非当前槽 |
| `slot_policy` | 0=按 ab_slot；1=自动；v1 允许 0/1 |
| `file_table_offset` | 必须 128 |
| `file_table_count` | 1..16；v1 必须 2 |
| `file_entry_size` | 80 |
| `total_size` | 整个包文件长度；必须与 payload/签名边界自洽 |
| `reserved` | 0 |

v1 解析顺序：长度 → magic → version/header_size → CRC → flags（含拒签名）→ 字符串 NUL/ASCII → 目标 → 长度边界 → 文件表。

### 4.3 文件表项（80 B）

```text
# BEGIN RECOVERY-FILE-ENTRY-LAYOUT
0x00 40 path
0x28 4 file_offset
0x2C 4 file_length
0x30 32 sha256
# END RECOVERY-FILE-ENTRY-LAYOUT
```

- `path`：ASCII，40 B 内 NUL 终止；不以 `/` 开头；不含 `..`、`\`、空字节中间段；v1 白名单 `chaos_link.ko`、`sup.ko`。
- `file_offset`：相对 payload 起点；`file_offset + file_length <= payload_length`。
- `file_length`：>0；不得与其它项重叠。
- `sha256`：该文件切片哈希；全零非法。
- 文件表项按 path 排序、无重复；link 按表顺序落盘。

### 4.4 v1 校验与 v2 签名预留

v1 **只做**：

1. 包头 CRC + magic/version/header_size；
2. device/firmware/target_id 与当前固件/目标一致；
3. payload SHA-256；
4. 逐文件 SHA-256；
5. 槽位/空间/路径白名单。

v1 **不做**：签名、证书链、防回滚计数器。`HAS_SIGNATURE` 或 `signature_length != 0` 必须返回 `SIGNATURE_UNSUPPORTED`，不能降级为“哈希就算验过”。v2 在 `signature_offset` 放签名块（建议 Ed25519/ECDSA P-256，格式单独冻结），并把 `SIGNED_PKG` 置位。

---

## 5. A/B 目录布局与启动选择器

### 5.1 布局

```text
/data/chaos/
  chaos_link.ko            # 现有扁平安装（兼容回退）
  sup.ko
  compat.status            # guard 输出
  boot/
    target                 # 一行：<device> <firmware> <target_id> [fingerprint]
    boot_id                # 每次 guard 运行递增的十进制计数
    current                # 本次启动选中的槽：a|b|flat
    next                   # APPLY 写入的待试槽：a|b
    last_good              # 最近一次 link.ok 确认的槽
    last_result            # status=... slot=... reason=... boot_id=... at=...
    attempts               # 连续未 healthy 次数
    link.ok                # link 健康标记，内容=确认的 boot_id
    sup.ok                 # sup 健康标记，内容=确认的 boot_id
    a/
      chaos_link.ko
      sup.ko
      manifest             # key=value：target/firmware/device/package_version/payload_sha256
      ready                # 最后写；存在=本槽完整
    b/ ...                 # 同 a
    staging/<session_id>/  # 上传中；成功后清理
```

### 5.2 选择规则（guard 实现）

1. 读 `boot_id`、`current`、`attempts`、`last_good`、`link.ok`。
2. 若 `link.ok == 上一次 boot_id`：上轮 link 健康 → `last_good=上一次 current`，`attempts=0`。
3. 否则 `attempts += 1`。`attempts > 3` 时回退到 `last_good`（有效才用），清 `next`，`last_result=rolled_back`。
4. `next` 存在且槽完整（`ready`、两个 `.ko`、`manifest.target` 匹配 `target`）→ 选中 `next`，写 `current=next`，删 `next`，`last_result=trying`。
5. `next` 存在但无效 → 删 `next`，`last_result=rolled_back reason=next_invalid`，回到 `last_good/current`。
6. 无 `next`：选 `current`；无效则 `last_good`；再无效则 `a`/`b`；都无则扁平 `/data/chaos/*.ko`（`slot=flat`）。
7. 递增 `boot_id` 并写回；按固件匹配结果决定是否加载。
8. 加载 link → 检查 `/dev/chaos_link` → 加载 sup。link 成功后由 link 自己写 `link.ok=<boot_id>` 和 `last_result=healthy`；sup 成功后写 `sup.ok`。
9. 失败回退不擦旧槽：旧 `last_good` 目录保持原样，只改选择器文件。

### 5.3 槽完整性与原子性

- `ready` 必须最后写；没有 `ready` 的槽一律不可启动。
- 写入顺序：临时目录 → 两个 `.ko` → 逐文件 fsync → `manifest` → fsync → `ready` → fsync 目录 → 原子替换槽目录（或先清空目标槽再 rename 临时目录）。
- 目标槽必须是**非当前槽**；不允许覆盖正在运行的槽。
- `next`/`current`/`last_good` 用“写 tmp + rename”更新；失败时保留旧值，不能出现半行内容。

---

## 6. 状态机

### 6.1 状态

| 状态 | 含义 | 持久化位置 |
|---|---|---|
| `idle` | 无会话/已清理 | 内存 |
| `uploading` | BEGIN 成功，正在收 payload | 内存 + staging |
| `committed` | 哈希/目标校验通过，已落目标槽 | 槽 `ready` + `last_result` |
| `pending_reboot` | `next` 已写，等待重启 | `next` + `last_result` |
| `trying` | 重启后 guard 选中新槽，尚未确认健康 | `last_result=status=trying` |
| `healthy` | link 已初始化并写 `link.ok` | `link.ok` + `last_result=healthy` |
| `rolled_back` | 新槽失败/无效，已回退 | `last_result=status=rolled_back` |
| `failed` | 本次会话或落盘失败 | `last_result` + `last_error` |

### 6.2 迁移

```text
idle --BEGIN--> uploading --WRITE*--> uploading --COMMIT--> committed
committed --APPLY--> pending_reboot --REBOOT/断电--> (重启) --> trying
trying --link.ok--> healthy
trying --guard attempts>3--> rolled_back
uploading/committed --ABORT/超时/错误--> idle/failed
pending_reboot --ABORT--> idle（删 next，目标槽 ready 作废）
healthy --新 BEGIN--> uploading
rolled_back/failed --ABORT/HELLO--> idle（只清会话，不改选择器）
```

### 6.3 与 `link_status` 的映射

192 B ABI 的 `recovery` 只有 6 个值，装不下 8 态。v1 不改布局，映射如下：

| 协议状态 | `link_status.recovery` | `link_status.flags` |
|---|---|---|
| idle | `IDLE(0)` | 0 |
| uploading | `RECEIVING(1)` | 0 |
| committed | `WRITING(3)` | 0 |
| pending_reboot | `PENDING_REBOOT(4)` | 0 |
| trying | `IDLE(0)` | `0x01 TRYING` |
| healthy | `IDLE(0)` | `0x02 HEALTHY` |
| rolled_back | `IDLE(0)` | `0x04 ROLLED_BACK` |
| failed | `FAILED(5)` | 0 |

`flags` 的 bit0..2 是对现有 `reserved` 语义的 v1 解释，不改 magic/version/offset；`sup` 健康另置 `0x08 SUP_OK`，guard 匹配置 `0x10 GUARD_OK`。`SIGNED_PKG` 对应 `0x20`，v1 必须为 0。

---

## 7. 错误码

CCN1 的 `status` 是 1 字节。低段沿用现有 `CcStatus`，恢复专用从 `0x20` 开始：

| 值 | 名称 | 典型场景 | `last_error` |
|---|---|---|---|
| 0x00 | OK | 成功 | 0 |
| 0x01 | BAD | 参数/格式错误 | -22 |
| 0x02 | NOTFOUND | 文件/槽不存在 | -2 |
| 0x03 | ACCESS | 权限/策略拒绝 | -13 |
| 0x04 | EXIST | 目标已存在 | -17 |
| 0x07 | NOSPACE | 空间不足 | -28 |
| 0x08 | BUSY | 已有活动会话 | -16 |
| 0x09 | IO | 读写/fsync 失败 | -5 |
| 0x0A | CRC | CCN1 CRC 错 | -22 |
| 0x0B | SEQUENCE | offset 乱序/重复不匹配 | -22 |
| 0x0C | UNSUPPORTED | op/能力不支持 | -38 |
| 0x0D | TOO_LARGE | 超过 8 MiB/帧上限 | -27 |
| 0x0E | PENDING | 操作未完成 | -11 |
| 0x20 | BAD_MAGIC | 包头 magic 错 | -22 |
| 0x21 | BAD_VERSION | 包头/协议版本不支持 | -38 |
| 0x22 | BAD_HEADER | header_size/CRC/flags 非法 | -22 |
| 0x23 | TARGET_MISMATCH | device/firmware/target 不匹配 | -22 |
| 0x24 | HASH_MISMATCH | payload/文件 SHA-256 不符 | -22 |
| 0x25 | SIGNATURE_UNSUPPORTED | 带签名标志/length | -38 |
| 0x26 | STATE | 当前状态不允许该 op | -22 |
| 0x27 | RANGE | offset/length 越界 | -34 |
| 0x28 | SLOT | 目标槽等于当前槽/槽非法 | -22 |
| 0x29 | GUARD_BLOCKED | 固件不匹配/选择器拒绝 | -13 |
| 0x2A | REBOOT_DENIED | 未 APPLY 或状态不对 | -13 |
| 0x2B | SESSION | session_id 不存在/不匹配 | -2 |
| 0x2C | FILE_TABLE | 文件表非法/重复/路径越界 | -22 |
| 0x2D | NO_SPACE | 槽/暂存空间不足 | -28 |
| 0x2E | NOT_APPLIED | APPLY 前调用后置操作 | -11 |
| 0x2F | INTERNAL | 未分类内部错误 | -5 |

客户端规则：`status` 非 0 一律不当作成功；未知码按“失败 + 可重试”处理，但不能自动重发非幂等 op（COMMIT/APPLY/REBOOT）。

---

## 8. 超时与重试

| op | 单次超时 | 重试 | 规则 |
|---|---|---|---|
| HELLO | 2 s | 3 次 | 退避 250/500/1000 ms；失败换载波/提示安装器 |
| INFO | 2 s | 2 次 | 只读，可重试 |
| BEGIN | 5 s | 2 次 | 同 session_id 幂等；第二次先 INFO 查是否已建会话 |
| WRITE | 3 s | 3 次 | 同 offset 同数据幂等；窗口 ≤8；超时重发前先 INFO 对齐 `received_bytes` |
| COMMIT | 30 s | 1 次 | 只在 INFO 显示未提交时重试；已提交直接读结果 |
| APPLY | 5 s | 0 次 | 超时后重连读 INFO/last_result，禁止盲发 |
| ABORT | 3 s | 2 次 | 幂等 |
| REBOOT | 2 s | 0 次 | 应答后必然断连；不重发 |
| LOG | 2 s | 2 次 | 只读 |

会话级：

- 60 s 无任何请求 → Link 自动 ABORT，回 `idle`。
- 120 s 无 WRITE → 同上，防半包占空间。
- 单次会话最大 8 MiB；超出 `TOO_LARGE`。
- 任何超时/断连后，客户端先 ABORT/等清理，再重新 BEGIN；v1 不支持断点续传。

---

## 9. 启动 guard

模板：`installer/boot/chaos-guard.sh`（本次新增，未接入 `chaos_installer.lua`）。

### 9.1 输入

| 输入 | 来源 | 缺失时 |
|---|---|---|
| 当前固件版本 | `getprop ro.build.version`，回退 `/etc/build.prop` 的 `ro.build.version=` | `status=unknown_firmware`，跳过加载，退出 0 |
| 当前设备 | `getprop ro.product.device` / `ro.product.model` | 记 `unknown`，版本仍可判 |
| 当前指纹 | `getprop ro.build.fingerprint` | 有期望指纹才比；读不到则仅版本匹配 |
| 期望目标 | `/data/chaos/boot/target` 一行，或脚本 `@EXPECT_*@` 注入值 | 用 10p/3.101.043/10p-3.101.043 默认值 |
| 槽状态 | `/data/chaos/boot/{a,b}` 的 `ready`/`manifest`/两个 `.ko` | 回退扁平 `/data/chaos/*.ko` 或 `no_slot` |

**不依赖**任何 `CHAOS_SYM_*` 地址、不读 `/dev/chaos*` 判断版本。

### 9.2 输出

`/data/chaos/compat.status`（key=value，一行一项）：

```text
format=1
status=ok|degraded|mismatch|unknown_firmware|no_slot|link_failed|error
reason=firmware_match|firmware_mismatch|device_mismatch|fingerprint_mismatch|...
current_device=10p
current_version=3.101.043
current_fingerprint=...
expected_device=10p
expected_version=3.101.043
expected_target=10p-3.101.043
slot=a|b|flat
boot_id=12
at=1764...
```

- `ok`：版本匹配，link + sup 都加载成功。
- `degraded`：版本匹配、link 活着，sup 缺失/加载失败（可恢复态）。
- `link_failed`：版本匹配但 link insmod/节点检查失败；不加载 sup。
- `mismatch`/`unknown_firmware`/`no_slot`：安全跳过，设备正常开机。

### 9.3 退出码与调用约定

- **0**：已处理（匹配并加载，或不匹配安全跳过）。调用方不得因 status 非 ok 重启/重试。
- **2**：脚本自身无法运行（解释器/基础工具缺失）。调用方也按“跳过”处理，不循环。

推荐 `/data/rc.d/chaos.sh` 未来改成：

```sh
sh /data/chaos/boot/chaos-guard.sh
# guard 内部按 compat.status 决定是否 insmod；不要再直接 insmod 旧模块
```

guard 自己写 `last_result`、`current`、`next`、`attempts`；安装器/App **不得**并发改这些文件。

---

## 10. 与安装器体检、App 的交互边界

### 10.1 安装器

- 部署：`chaos_link.ko`、`sup.ko`、`chaos-guard.sh`、`boot/target`、`boot/a|b` 初始槽、`/data/rc.d/chaos.sh`。
- 体检：**分别**读 `/dev/chaos`、`/dev/chaos_link` 和 `compat.status`；不能因 `/dev/chaos` 不存在就断言“整机没 Chaos”。
- 只修一层：link 缺失/损坏 → 只重装 link；sup 异常 → 只重装 sup；固件不匹配 → 提示装匹配版本/回退，不覆盖可用旧版。
- 安装器不执行恢复上传，不写 `current/next/last_result`；这些只属于 guard 与 link。
- 现有 `chaos_installer.lua` 仍直接 `insmod /data/chaos/sup.ko`，本稿**不改**；接入 guard 是后续独立变更（L-08）。

### 10.2 App（ChaosConnect）

- 先发 `RECOVERY_HELLO(0x74)`：
  - 有应答 → 走恢复通道，读 INFO，展示 `state/slot/last_result`；
  - `UNSUPPORTED`/超时 → 回退普通连接或提示用安装器；不能把“link 不在”当成“设备变砖”。
- 恢复包必须来自**已知稳定列表**，App 本地先校 magic/device/firmware/target/长度；不提供“任意 .ko 上传”。
- 上传流程：HELLO → INFO → BEGIN → WRITE(顺序) → COMMIT → APPLY → REBOOT；每步显示进度与错误码。
- REBOOT 必须用户二次确认；发一次后等设备重启，重连读 INFO/last_result，不自动重发。
- 固件不匹配时 App **不假装能连**：提示“当前固件无匹配 Chaos，请用安装器”（28 文档 §3.3）。
- App 不直接写 `/data/chaos/boot/*`，不调用安装器私有接口。

### 10.3 迁移期 BT 互斥

- link 与 sup bridge 不能同时占 SCN19/私有 L2；恢复会话要求 sup bridge 关闭。
- 正常业务仍走 sup 时，App 不应同时向 link 发恢复包；HELLO 的 caps 会说明可用性。
- 这条是 L-03/L-06 的硬约束，不能靠“谁先 attach 谁赢”。

---

## 11. 未验证项（必须如实标注）

| 项 | 状态 | 影响 |
|---|---|---|
| 真机 `insmod` / `/dev/chaos_link` / BT SCN19 独立 owner | **未验证** | 恢复通道能否在 sup 崩后存在的前提 |
| 签名/证书链 | **未实现** | v1 只有哈希+目标校验，不能防恶意包 |
| 断电/掉电原子性 | **未验证** | `ready`/rename/fsync 在 `/data` 文件系统上的真实行为未知 |
| A/B 回退真机行为 | **未验证** | guard 只做 host 逻辑；未在设备上跑过 3 次失败回退 |
| 设备 shell 能力 | **未验证** | `getprop`、`/etc/build.prop`、`mv`、`$((...))`、`read` 在目标固件上的可用性 |
| 空间检查 | **未验证** | 只有设计值；未测 `/data` 实际余量与 8 MiB 包 |
| CCN1 与 `0x70..0x73` 共存 | **未验证** | 同一分发器上的 op 冲突需 D1 拍板 |
| 重启语义 | **未验证** | 固件 reboot 调用/权限/掉电时机 |
| 多设备/多固件 | **未开始** | target/manifest 已留字段，未做 9 Pro/.036 |

host 测试只覆盖**包头布局、魔数、字段偏移、长度边界、文件表/路径/槽位校验**，不覆盖固件、传输、写盘。

---

## 12. 需要拍板的点

1. **D1 opcode 冲突**：恢复块用 `0x74..0x7F`（本稿），还是把既有设置命令 `0x70..0x73` 迁走？在拍板前实现不得占用 `0x70..0x73`。
2. **D2 签名时间点**：v1 是否接受“仅哈希+目标校验”上线？若恢复包可能被中间人替换，必须等签名（v2）再开放远程恢复。
3. **D3 `link_status.flags` 语义**：是否同意用 bit0..4 表示 trying/healthy/rolled_back/sup_ok/guard_ok，而不升 layout version？
4. **D4 健康判定**：槽 healthy 只认 `link.ok`（本稿），还是必须 `sup.ok` 才算成功？后者会让 sup 业务 bug 触发 A/B 回退。
5. **D5 包上限**：8 MiB 是否够 `link+sup`？需要按真实 `sup.ko` 体积与 `/data` 余量复核。
6. **D6 兼容回退**：guard 在无槽时是否允许扁平 `/data/chaos/*.ko`（本稿允许，`slot=flat`）？还是强制只有 A/B 才加载？
7. **D7 guard 是否直接 insmod**：本模板按任务要求“匹配才 insmod link/sup”实现；若希望 guard 只做判定，需要把 insmod 移回 `chaos.sh` 并改退出码约定。
8. **D8 target 文件格式**：一行 `device firmware target [fingerprint]` 是否由安装器生成？指纹字段是否必须？

---

## 13. 验证命令

```sh
cd projects/Chaos-Module
python tools/test_recovery_header.py
```

预期：所有用例 PASS；测试会解析本文 §4.2/§4.3 的 `RECOVERY-*-LAYOUT` 机器可读块，逐字段核对偏移/长度，防止文档与实现漂移。

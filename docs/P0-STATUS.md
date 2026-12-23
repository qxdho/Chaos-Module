# P0 实施状态与决策记录

> 2026-12-01 · 记录本轮“开始实施”后的真实产出、拍板与未完成项。
> 基线提交：`c3f6570` + 工作树既有改动；本轮未 commit、未 push。

## 1. 已完成并验证

| 项 | 产出 | 验证 |
|---|---|---|
| 安装器瘦身 | `installer/chaos_installer.lua` 删除 fetch/HTTPS/插件加载/settings 注入/自启动启停；新增只读环境检查；只在缺失时部署 `chaos.sh` | `python tools/test_installer.py` → **16/16 OK** |
| Link 状态块 | `supervisor/link/link_status.h/.c`，192B、17 字段 | `python tools/test_link_status.py` → **PASS** |
| Link 模块 | `supervisor/link/link.c`、`build.sh`；独立 `/dev/chaos_link` 骨架 | 手工 clang/ld.lld → `chaos_link.ko` **5624 B**（含 recovery_pkg）；零未定义符号；`verify_chaos_ko.py` 通过 |
| 恢复协议 v1 | `docs/RECOVERY-PROTOCOL.md`、`installer/boot/chaos-guard.sh`、`tools/test_recovery_header.py` | **15/15 PASS** |
| 恢复包解析 | `supervisor/link/recovery_pkg.c`、`tools/test_recovery_pkg.py` | **11/11 PASS**；无 malloc；SHA-256/表项/边界 |
| BT 仿真 | `tools/probe_link_bt.py`、`docs/BT-PROBE-RESULTS.md` | PASS；3 个 L1 升 L2（client_create/pipe_open/pipe_close） |
| BT stage1 测试模块 | `supervisor/link/link_bt.*`、`bt_addresses.h`、`dist/10p-3.101.043/link/chaos_link-stage1.ko` | 6580 B；仅调 `bt_client_create`；待真机 |
| BT stage1 安装包 | `dist/10p-3.101.043/chaos-installer-10p-3.101.043-v1.2.48-link-stage1.bin` | 2,423,446 B；部署并当前会话加载 link；不写 rc.d |
| BT stage2 | `chaos_link-stage2.ko` 7112 B；SPP register+server start | 测试包 `...-link-stage2.bin`；待真机 |
| 真机 stage1 | 用户确认 `BT 正常` | `/dev/chaos_link` 节点 + client_create 通过 |
| 裸地址盘点 | `tools/fwauto/scan_raw_addresses.py`、`docs/RAW-ADDRESS-INVENTORY.md` | 200 文件；代码地址 953（去重 718）；注释 491 |
| 基线 | `docs/BASELINE-2026-12-01.md` | 70 页；环境/测试现状 |

## 2. 本轮拍板

1. **安装器**：只做部署、注册、体检、修复；自启动启停交外部管理器。
2. **安装器已删除项**：fetch/HTTPS/settings 注入保持删除；替代功能落地前**不发版**。
3. **Link**：第一版只做最小恢复模块；独立占 BT 未验证前不搬 7+2 裸地址。
4. **恢复包 v1**：允许无签名；只校验 SHA-256 + device + firmware + target，并要求用户确认。
5. **恢复 opcode**：用 `0x74..0x7C`；`0x70..0x73` 已被 settings 命令占用，不复用。
6. **恢复上限**：包 8 MiB；A/B 两槽；失败三次回退 last_good；允许无槽时扁平回退。
7. **真机/固件**：用户有 10 Pro 真机；3.101.043 AP 已缓存于 `.tools/firmware/vela_ap_3.101.043.bin`，SHA-256 `519307...56ec`，与目标一致。

## 3. 未完成/阻塞

| 项 | 状态 | 下一步 |
|---|---|---|
| Link 独立 BT | 9 个地址最高 L2、无 L3；3 个 L1 在仿真中 | 用真实 AP 做 Unicorn 探针；再真机单点验证 |
| Link 恢复实现 | 只有协议/状态/命令桩 | 实现 CRP1 解析、A/B 写入、guard 接入 |
| 安装器部署 Link | 未做 | Link 可用后加 `chaos_link.ko` 部署与启动脚本顺序 |
| fetch/HTTPS/settings 替代 | 未做 | 迁到 Chaos 本体或插件；在此之前不发版 |
| `test_plugin` / `test_firmware_symbols` | 本机 Windows 临时目录 ACL 阻塞 | 换 CI/Linux 或提权环境跑；不是用例失败 |

## 4. 复现命令（工作目录 `projects/Chaos-Module`）

```powershell
. ..\..\.tools\env.ps1
python tools/test_installer.py
python tools/test_link_status.py
python tools/test_recovery_header.py
python tools/fwauto/scan_raw_addresses.py
```

Link 手工构建（绕过当前沙箱的 `sh` 限制）：

```powershell
. ..\..\.tools\env.ps1
# clang 编 link_status.c/link.c；ld.lld -r -T tools/merge_sections.ld
python tools/normalize_ko_relocs.py supervisor/link/chaos_link.ko
python tools/verify_chaos_ko.py supervisor/link/chaos_link.ko
```

## 5. 下一步顺序

1. `bt-probe`：用真实 AP 把 3 个 L1 地址升到 L2/L3 可判定；解决 `bt_adapter_get_instance` 歧义。
2. `recovery-impl`：CRP1 解析/状态机/A-B 路径；先不碰 BT。
3. Link BT 最小载波：单 owner 互斥、client_create→SPP register→server start→pipe；真机只调一个入口。
4. 安装器部署 `chaos_link.ko` + guard 启动脚本；真机验证 Link 独立 HELLO。
5. 再谈恢复包端到端（App 上传→A/B→重启→回退）。

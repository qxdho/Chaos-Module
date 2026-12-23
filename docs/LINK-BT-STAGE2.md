# LINK-BT-STAGE2：SPP 注册与 server start

> 2026-12-01 · 真机未验证。stage1（节点 + client_create）已真机显示 `BT 正常`。

## 本阶段做什么

在 stage1 的独立任务里，client 创建成功后继续：

1. 注册 SPP app：`0x0c3b14d1`；
2. 启动 SCN19 server：`0x0c3b152d`；
3. UUID 与 `android_radio.inc:258` 一致：
   `43434e31-0001-4a10-8000-4348414f5301`；
4. 不 open pipe、不收发任何字节。

状态块新增诊断（`reserved[]`，不属于 192B ABI 契约）：

| 偏移 | 字段 | 含义 |
|---|---|---|
| 0x40 | reserved[0] | client 指针非空 |
| 0x44 | reserved[1] | task_spawn pid |
| 0x48 | reserved[2] | BT last_error |
| 0x4C | reserved[3] | SPP app 注册成功 |
| 0x50 | reserved[4] | server start 成功 |
| 0x54 | reserved[5] | server start 返回值 |
| 0x58 | reserved[6] | 最近一次 SPP 连接/代理回调状态 |

`bt_state=2` 且 `reserved[4]=1` 才表示 server start 成功；`bt_state=3` 看 `last_error`。

## 构建

```sh
LINK_BT_STAGE=2 sh supervisor/link/build.sh
# 输出 dist/10p-3.101.043/link/chaos_link-stage2.ko
```

安装包：

```sh
python tools/build.py --firmware 10p-3.101.043 \
  --skip-ko --skip-fetch --no-icons --link-stage2
# 输出 dist/10p-3.101.043/chaos-installer-10p-3.101.043-...-link-stage2.bin
```

## 测试前提

**先关闭 ChaosConnect 的“启用”**。Sup 的 bridge 和 Link 都会注册 SCN19；两个 owner 同时起会冲突。

测试包只在安装器本次会话加载 Link，不写 `/data/rc.d`；重启后不会自动加载。

## 失败判读

| 现象 | 可能原因 |
|---|---|
| `BT 失败 (-602)` | SPP app register 返回 0 |
| `BT 失败 (其他负值)` | server start 返回错误，常见为 SCN19 已被 Sup 占用 |
| `BT 正常` 但手机连不上 | server 起了，但还没有 pipe/CCN1 收发（stage3） |

## 下一步

stage3 才处理 proxy path → pipe open/read/write，以及 CCN1 帧。不要在 stage2 就声称“能传恢复包”。

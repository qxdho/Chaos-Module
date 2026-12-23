#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
#
# chaos-guard.sh —— 启动兼容闸门 / A-B 选择器模板（v1）
#
# 由 /data/rc.d/chaos.sh 在开机时调用；本脚本只做四件事：
#   1. 读当前固件版本/指纹（getprop 或 /etc/build.prop，不依赖任何 Chaos 地址）；
#   2. 与 /data/chaos/boot/target 或脚本内期望值比对；
#   3. 选择 A/B 槽、处理 next/last_good/attempts、写 last_result；
#   4. 匹配才 insmod link（先）与 sup（后），并写 /data/chaos/compat.status。
#
# 不匹配时写 compat.status 并退出 0（绝不阻塞开机、绝不加载旧模块）。
# 退出码：0 = 已处理（加载或安全跳过）；2 = 脚本自身无法运行（调用方按跳过处理）。
#
# 模板约定：
#   - 期望值优先从 /data/chaos/boot/target 读取，格式一行：
#         <device> <firmware> <target_id> [fingerprint]
#     缺失时退回下面 @EXPECT_*@ 占位值；构建/安装可 sed 替换。
#   - 槽目录 /data/chaos/boot/<a|b>/ 必须含 chaos_link.ko、sup.ko、manifest、ready。
#   - 没有可用槽时退回 /data/chaos/*.ko（现有安装布局），标记 slot=flat。
#   - 本脚本不写 /data/chaos/boot/current|next|last_good 以外的东西；
#     link/sup 健康标记由模块自己写 link.ok / sup.ok。
set +e

BOOT_DIR=/data/chaos/boot
DATA_DIR=/data/chaos
COMPAT="$DATA_DIR/compat.status"
COMPAT_TMP="$DATA_DIR/compat.status.tmp"
AS_LOG="$DATA_DIR/autostart.log"
TARGET_FILE="$BOOT_DIR/target"
MAX_ATTEMPTS=3

# 未注入时的安全默认值；仅对 10p/3.101.043 生效。
EXPECT_DEVICE='@EXPECT_DEVICE@'
EXPECT_FIRMWARE='@EXPECT_FIRMWARE@'
EXPECT_TARGET='@EXPECT_TARGET@'
EXPECT_FINGERPRINT='@EXPECT_FINGERPRINT@'
[ "$EXPECT_DEVICE" = '@EXPECT_DEVICE@' ] && EXPECT_DEVICE=10p
[ "$EXPECT_FIRMWARE" = '@EXPECT_FIRMWARE@' ] && EXPECT_FIRMWARE=3.101.043
[ "$EXPECT_TARGET" = '@EXPECT_TARGET@' ] && EXPECT_TARGET=10p-3.101.043
[ "$EXPECT_FINGERPRINT" = '@EXPECT_FINGERPRINT@' ] && EXPECT_FINGERPRINT=''

log() {
    echo "$*" >> "$AS_LOG" 2>/dev/null
}

now() {
    v=$(date +%s 2>/dev/null)
    [ -n "$v" ] || v=0
    echo "$v"
}

# getprop 优先，其次 /etc/build.prop。只用 shell 内建，不依赖 grep/sed。
prop() {
    v=$(getprop "$1" 2>/dev/null)
    [ -n "$v" ] && { echo "$v"; return 0; }
    [ -f /etc/build.prop ] || return 1
    while IFS='=' read -r k val; do
        [ "$k" = "$1" ] && { echo "$val"; return 0; }
    done < /etc/build.prop
    return 1
}

manifest_get() {
    [ -f "$1/manifest" ] || return 1
    while IFS='=' read -r k val; do
        [ "$k" = "$2" ] && { echo "$val"; return 0; }
    done < "$1/manifest"
    return 1
}

slot_ready() {
    d="$BOOT_DIR/$1"
    [ -d "$d" ] || return 1
    [ -f "$d/ready" ] || return 1
    [ -f "$d/chaos_link.ko" ] || return 1
    [ -f "$d/sup.ko" ] || return 1
    [ -f "$d/manifest" ] || return 1
    if [ -n "$EXPECT_TARGET" ]; then
        t=$(manifest_get "$d" target)
        [ "$t" = "$EXPECT_TARGET" ] || return 1
    fi
    return 0
}

write_compat() {
    # $1=status $2=reason $3=slot $4=boot_id
    body="format=1
status=$1
reason=$2
current_device=$CUR_DEVICE
current_version=$CUR_FW
current_fingerprint=$CUR_FP
expected_device=$EXPECT_DEVICE
expected_version=$EXPECT_FIRMWARE
expected_target=$EXPECT_TARGET
slot=$3
boot_id=$4
at=$(now)
"
    echo "$body" > "$COMPAT_TMP" 2>/dev/null || return 1
    mv "$COMPAT_TMP" "$COMPAT" 2>/dev/null || {
        echo "$body" > "$COMPAT" 2>/dev/null || return 1
    }
    return 0
}

# ---------- 期望目标 ----------
if [ -f "$TARGET_FILE" ]; then
    read -r t_dev t_fw t_target t_fp < "$TARGET_FILE"
    [ -n "$t_dev" ] && EXPECT_DEVICE="$t_dev"
    [ -n "$t_fw" ] && EXPECT_FIRMWARE="$t_fw"
    [ -n "$t_target" ] && EXPECT_TARGET="$t_target"
    [ -n "$t_fp" ] && EXPECT_FINGERPRINT="$t_fp"
fi

# ---------- 当前固件 ----------
CUR_DEVICE=$(prop ro.product.device)
[ -n "$CUR_DEVICE" ] || CUR_DEVICE=$(prop ro.product.model)
CUR_FW=$(prop ro.build.version)
[ -n "$CUR_FW" ] || CUR_FW=$(prop ro.miui.version)
CUR_FP=$(prop ro.build.fingerprint)

CUR_DEVICE=${CUR_DEVICE:-unknown}
CUR_FW=${CUR_FW:-}
CUR_FP=${CUR_FP:-unknown}

mkdir -p "$BOOT_DIR" 2>/dev/null

# ---------- A/B 健康记账 ----------
boot_id=0
[ -f "$BOOT_DIR/boot_id" ] && read -r boot_id < "$BOOT_DIR/boot_id"
case "$boot_id" in
    ''|*[!0-9]*) boot_id=0 ;;
esac
prev_boot_id=$boot_id

prev_current=''
[ -f "$BOOT_DIR/current" ] && read -r prev_current < "$BOOT_DIR/current"
case "$prev_current" in a|b|flat) ;; *) prev_current='' ;; esac

attempts=0
[ -f "$BOOT_DIR/attempts" ] && read -r attempts < "$BOOT_DIR/attempts"
case "$attempts" in ''|*[!0-9]*) attempts=0 ;; esac

last_good=''
[ -f "$BOOT_DIR/last_good" ] && read -r last_good < "$BOOT_DIR/last_good"
case "$last_good" in a|b) ;; *) last_good='' ;; esac

healthy=0
if [ -f "$BOOT_DIR/link.ok" ] && [ -s "$BOOT_DIR/link.ok" ]; then
    read -r ok_id < "$BOOT_DIR/link.ok"
    [ "$ok_id" = "$boot_id" ] && healthy=1
fi

if [ "$healthy" = 1 ]; then
    [ -n "$prev_current" ] && { last_good=$prev_current; echo "$prev_current" > "$BOOT_DIR/last_good" 2>/dev/null; }
    attempts=0
else
    attempts=$((attempts + 1))
fi

# ---------- 选槽 ----------
slot=''
result_reason=''
next=''
[ -f "$BOOT_DIR/next" ] && read -r next < "$BOOT_DIR/next"
case "$next" in a|b) ;; *) next='' ;; esac

# 3 次都没有 link.ok：回退到 last_good，不再试 next。
if [ "$attempts" -gt "$MAX_ATTEMPTS" ]; then
    if [ -n "$last_good" ] && slot_ready "$last_good"; then
        slot=$last_good
        result_reason="attempts_exhausted"
        echo 0 > "$BOOT_DIR/attempts" 2>/dev/null
        attempts=0
        rm -f "$BOOT_DIR/next" 2>/dev/null
        next=''
    fi
fi

if [ -z "$slot" ] && [ -n "$next" ]; then
    if slot_ready "$next"; then
        slot=$next
        result_reason="trying_next"
    else
        rm -f "$BOOT_DIR/next" 2>/dev/null
        result_reason="next_invalid"
        next=''
    fi
fi

if [ -z "$slot" ]; then
    if [ -n "$prev_current" ] && slot_ready "$prev_current"; then
        slot=$prev_current
    elif [ -n "$last_good" ] && slot_ready "$last_good"; then
        slot=$last_good
    elif slot_ready a; then
        slot=a
    elif slot_ready b; then
        slot=b
    fi
fi

load_dir=''
if [ -n "$slot" ]; then
    load_dir="$BOOT_DIR/$slot"
else
    # 兼容现有扁平安装：/data/chaos/chaos_link.ko + sup.ko
    if [ -f "$DATA_DIR/chaos_link.ko" ]; then
        slot=flat
        load_dir=$DATA_DIR
    fi
fi

boot_id=$((prev_boot_id + 1))
echo "$boot_id" > "$BOOT_DIR/boot_id" 2>/dev/null
if [ -n "$slot" ]; then
    echo "$slot" > "$BOOT_DIR/current" 2>/dev/null
fi

if [ -z "$slot" ]; then
    write_compat no_slot "no_ready_slot"
    log "guard: no ready slot; skip"
    exit 0
fi

# ---------- 固件匹配 ----------
if [ -z "$CUR_FW" ]; then
    write_compat unknown_firmware "firmware_version_unreadable" "$slot" "$boot_id"
    log "guard: cannot read firmware version; skip"
    exit 0
fi
if [ "$CUR_FW" != "$EXPECT_FIRMWARE" ]; then
    write_compat mismatch "firmware_mismatch" "$slot" "$boot_id"
    log "guard: firmware $CUR_FW != $EXPECT_FIRMWARE; skip"
    exit 0
fi
if [ -n "$EXPECT_DEVICE" ] && [ "$CUR_DEVICE" != unknown ] && [ "$CUR_DEVICE" != "$EXPECT_DEVICE" ]; then
    write_compat mismatch "device_mismatch" "$slot" "$boot_id"
    log "guard: device $CUR_DEVICE != $EXPECT_DEVICE; skip"
    exit 0
fi
if [ -n "$EXPECT_FINGERPRINT" ] && [ "$CUR_FP" != unknown ] && [ "$CUR_FP" != "$EXPECT_FINGERPRINT" ]; then
    write_compat mismatch "fingerprint_mismatch" "$slot" "$boot_id"
    log "guard: fingerprint mismatch; skip"
    exit 0
fi

# ---------- 写 last_result（trying / healthy / rolled_back） ----------
if [ "$result_reason" = "attempts_exhausted" ]; then
    lr="status=rolled_back slot=$slot reason=$result_reason"
elif [ "$healthy" = 1 ] && [ -z "$next" ]; then
    lr="status=healthy slot=$slot reason=link_ok"
elif [ "$result_reason" = "next_invalid" ]; then
    lr="status=rolled_back slot=$slot reason=next_invalid"
else
    lr="status=trying slot=$slot reason=${result_reason:-boot}"
fi
echo "$lr boot_id=$boot_id at=$(now)" > "$BOOT_DIR/last_result" 2>/dev/null

# ---------- 加载：link 先，sup 后 ----------
log "guard: load $load_dir link (slot=$slot boot=$boot_id)"
insmod "$load_dir/chaos_link.ko" chaos_link >> "$AS_LOG" 2>&1
rc=$?
if [ "$rc" -ne 0 ] && [ ! -e /dev/chaos_link ]; then
    write_compat link_failed "link_insmod_rc=$rc" "$slot" "$boot_id"
    log "guard: link insmod failed rc=$rc"
    exit 0
fi
if [ ! -e /dev/chaos_link ]; then
    write_compat link_failed "link_node_missing" "$slot" "$boot_id"
    log "guard: /dev/chaos_link missing"
    exit 0
fi

sup_state=ok
if [ -f "$load_dir/sup.ko" ]; then
    insmod "$load_dir/sup.ko" chaos_sup >> "$AS_LOG" 2>&1
    src=$?
    if [ "$src" -ne 0 ] && [ ! -e /dev/chaos ]; then
        sup_state=degraded
        log "guard: sup insmod failed rc=$src (link alive)"
    fi
else
    sup_state=degraded
    log "guard: sup.ko missing (link alive)"
fi

write_compat "$sup_state" "firmware_match" "$slot" "$boot_id"
log "guard: done status=$sup_state slot=$slot boot=$boot_id"
exit 0

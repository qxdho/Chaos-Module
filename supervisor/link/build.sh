#!/bin/sh
# 独立构建 chaos_link.ko —— 不改动 tools/build_ko.sh 与 supervisor 主构建。
#
# 用法:
#   sh supervisor/link/build.sh [输出路径]
#   CHAOS_FIRMWARE=10p-3.101.043 sh supervisor/link/build.sh
#   LINK_BT_STAGE=1 sh supervisor/link/build.sh   # 编入 client_create
#   LINK_BT_STAGE=2 sh supervisor/link/build.sh   # 再加 SPP register/server start
#   LINK_BT_STAGE=3 sh supervisor/link/build.sh   # 再加 pipe + 最小 CCN1
#
# 默认输出 dist/<target>/link/chaos_link-stage<0|1>.ko；中间产物在同目录 obj-stage<0|1>/。
# 源码目录不再放构建产物（仓库规则：产物进 dist/，不散落在 supervisor/）。
# LINK_BT_STAGE=0 时产物与改造前等价（bt_state=UNSUPPORTED）；
# LINK_BT_STAGE=1 时 ctor 末尾提交独立 task 调 bt_client_create（见 link_bt.c）。
#
# 前置：clang + ld.lld（可用 CLANG / LD_LLD 环境变量指定；否则找 PATH，
#       再退到工作区 .tools/llvm/*/bin）。
#
# 设计约束（与 chaos-fetch/build.py、tools/build_plugin.py 同源，043 场景已验证）：
#   - 软浮点、cortex-m33、-ffreestanding、零 libc；
#   - 零未定义符号（模块没有外部符号解析阶段）；
#   - .init_array 必须存在（ctor 注册 /dev 节点）；
#   - .data 必须有非零锚点（043 加载器要求）；
#   - .ARM.exidx/.ARM.extab 必须被 merge_sections.ld 丢弃。
set -eu

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
target=${CHAOS_FIRMWARE:-10p-3.101.043}
stage=${LINK_BT_STAGE:-0}
out=${1:-"$root/dist/$target/link/chaos_link-stage$stage.ko"}

case $stage in
  0|1|2|3) ;;
  *) echo "error: LINK_BT_STAGE must be 0, 1, 2 or 3 (got '$stage')" >&2; exit 1 ;;
esac

case $out in
  /*|[A-Za-z]:[\\/]*) ;;
  *) out="$(pwd)/$out" ;;
esac

fw_h="$root/symbol/$target/firmware.h"
ld_script="$root/tools/merge_sections.ld"
[ -f "$fw_h" ] || { echo "error: missing $fw_h" >&2; exit 1; }
[ -f "$ld_script" ] || { echo "error: missing $ld_script" >&2; exit 1; }

# rust-lld / ld.lld 是原生 Windows 程序；MSYS/Git sh 的 /e/... 形式在响应文件里
# 不会被转换，所以统一转成 E:/... 形式（与 tools/build_ko.sh 的 win() 相同）。
win() {
  if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; return; fi
  case "$1" in
    /[A-Za-z]/*) p=${1#/}; drive=${p%%/*}; printf '%s:/%s' "$drive" "${p#*/}" ;;
    *) printf '%s' "$1" ;;
  esac
}

find_tool() {
  # $1 = 环境变量名, $2 = 可执行名, $3 = 额外候选目录
  eval "override=\${$1:-}"
  if [ -n "$override" ] && [ -x "$override" ]; then printf '%s' "$override"; return 0; fi
  if command -v "$2" >/dev/null 2>&1; then command -v "$2"; return 0; fi
  if [ -n "${3:-}" ]; then
    for cand in "$3"/"$2" "$3"/"$2.exe"; do
      if [ -x "$cand" ]; then printf '%s' "$cand"; return 0; fi
    done
  fi
  return 1
}

tools_root=$(cd "$root/../.." 2>/dev/null && pwd || true)
llvm_bin=""
if [ -n "$tools_root" ] && [ -d "$tools_root/.tools/llvm" ]; then
  llvm_bin=$(ls -d "$tools_root"/.tools/llvm/*/bin 2>/dev/null | head -n 1 || true)
fi

cc=$(find_tool CLANG clang "$llvm_bin") || { echo "error: clang not found (set CLANG)" >&2; exit 1; }
lld=$(find_tool LD_LLD ld.lld "$llvm_bin") || { echo "error: ld.lld not found (set LD_LLD)" >&2; exit 1; }

# 中间产物放 dist/<target>/link/obj-stageN/；源码目录不再生成 .o/.ko。
obj_dir=${LINK_OBJ_DIR:-"$root/dist/$target/link/obj-stage$stage"}
mkdir -p "$obj_dir"
mkdir -p "$(dirname "$out")"

# 与 chaos-fetch/build.py / build_plugin.py 一致的 043 已验证参数。
CFLAGS="--target=arm-none-eabi -mcpu=cortex-m33 -mthumb -mfloat-abi=soft -Oz \
-ffreestanding -fno-builtin -fno-common -fno-stack-protector \
-fno-unwind-tables -fno-asynchronous-unwind-tables -fno-exceptions \
-fomit-frame-pointer -mlong-calls -fno-jump-tables \
-ffunction-sections -fdata-sections -Wall -Wextra -Werror \
-DLINK_BT_STAGE=$stage \
-I$here -include $fw_h"

echo "== chaos_link build =="
echo "   target : $target"
echo "   stage  : $stage"
echo "   clang  : $cc"
echo "   ld.lld : $lld"
echo "   out    : $out"

# shellcheck disable=SC2086
"$cc" $CFLAGS -c "$here/link_status.c" -o "$obj_dir/link_status.o"
"$cc" $CFLAGS -c "$here/recovery_pkg.c" -o "$obj_dir/recovery_pkg.o"
# shellcheck disable=SC2086
"$cc" $CFLAGS -c "$here/link.c" -o "$obj_dir/link.o"

objs="$(win "$obj_dir/link_status.o") $(win "$obj_dir/recovery_pkg.o") $(win "$obj_dir/link.o")"
if [ "$stage" -ge 1 ]; then
  # shellcheck disable=SC2086
  "$cc" $CFLAGS -c "$here/link_bt.c" -o "$obj_dir/link_bt.o"
  objs="$objs $(win "$obj_dir/link_bt.o")"
fi

"$lld" -r \
  -u module_initialize -u module_main -u link_ctor -u link_module_entry \
  -T "$(win "$ld_script")" \
  -o "$(win "$out")" \
  $objs

# 通用 ELF 校验：ET_REL/ARM/零未定义/.text/.init_array/重定位白名单。
py=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then py=$(command -v "$cand"); break; fi
done
if [ -z "$py" ] && [ -n "$tools_root" ] && [ -x "$tools_root/.tools/python/python.exe" ]; then
  py="$tools_root/.tools/python/python.exe"
fi
if [ -n "$py" ]; then
  "$py" "$root/tools/normalize_ko_relocs.py" "$out"
  # 与主模块同一条加载器约束：rust-lld -r 产出 sh_addr 全 0 的节布局，
  # 固件加载器要求 .text/.rodata/.data/.bss 连续非零地址。漏这一步会出现
  # “insmod 成功但节点没注册/点击崩溃”，所以 link 也必须过 fix_ko_layout。
  "$py" "$root/tools/fix_ko_layout.py" "$out"
  "$py" "$root/tools/verify_chaos_ko.py" "$out"
else
  echo "warning: python not found, skipped fix_ko_layout/verify_chaos_ko" >&2
fi

# 补充检查 .data 锚点与入口符号（verify_chaos_ko 不覆盖这两项）。
nm=""
if [ -n "$llvm_bin" ] && [ -x "$llvm_bin/llvm-nm.exe" ]; then nm="$llvm_bin/llvm-nm.exe"; fi
if [ -z "$nm" ] && command -v llvm-nm >/dev/null 2>&1; then nm=$(command -v llvm-nm); fi
if [ -n "$nm" ]; then
  syms=$("$nm" "$(win "$out")")
  for want in module_initialize module_main link_ctor link_read link_write g_data_anchor; do
    case "$syms" in
      *" $want"|*" $want"$'\n'*) ;;
      *) echo "error: missing symbol $want" >&2; exit 1 ;;
    esac
  done
  echo "symbols OK: module_initialize/module_main/link_ctor/link_read/link_write/g_data_anchor"
else
  echo "warning: llvm-nm not found, skipped symbol presence check" >&2
fi

echo "OK: $out"

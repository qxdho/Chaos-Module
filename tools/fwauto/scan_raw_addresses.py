#!/usr/bin/env python3
"""盘点 Chaos supervisor 源码里的裸固件地址（N-01 / Chaos Symbol ABI 准备）。

只读源码；不修改 supervisor/src。对 Rust/C 做轻量词法扫描，把
`0x0C......`、`0x1C......`、`0x20......`、`0x00......`（以及同一镜像里
`0x2C......` 只读别名域）的 8 位十六进制常量分成两类：

* 代码里的地址（参与编译）
* 注释里的历史地址/证据（不参与编译）
* 字符串里的地址（单独计数，既不进代码清单，也不当注释）

输出确定性的 JSON 清单，并可生成 Markdown 报告。只用标准库。
"""
from __future__ import annotations

import argparse
import bisect
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

TOOL_VERSION = 1

# 代码 / 注释 / 字符串：逐字符分类。
CODE, COMMENT, STRING = 0, 1, 2

DEFAULT_PREFIXES = ("0C", "1C", "20", "00", "2C")

# 8 位十六进制（允许 Rust 风格下划线分组，如 0x0C58_8629）。
ADDR_RE = re.compile(r"(?<![0-9A-Za-z_])0[xX]([0-9A-Fa-f](?:_?[0-9A-Fa-f]){7})(?![0-9A-Fa-f_])")

# supervisor 的地址空间划分见 supervisor/src/mem.rs::plausible_ptr。
SPACES = {
    "0c": ("flash-xip", "flash 代码/XIP 段"),
    "1c": ("psram-thunk", "段 B / PSRAM 跳转壳"),
    "2c": ("rodata-alias", "只读常量别名域"),
    "20": ("sram", "SRAM 数据/槽"),
    "00": ("sram-low", "低地址 SRAM 真身（Thumb 入口常见）"),
}

# 扫描范围：业务代码 + 手写 bridge/native hook。
# 明确排除 supervisor/network（第三方 lwIP）、supervisor/target（构建产物）、
# supervisor/tests（测试夹具），见报告“边界”。
SCOPES: tuple[tuple[str, tuple[str, ...], bool], ...] = (
    ("supervisor/src", (".rs",), True),
    ("supervisor/bridge", (".c", ".h", ".inc"), True),
    ("supervisor/corona_vendor", (".c", ".h", ".inc"), True),
    ("supervisor/syspatch_blur", (".c", ".h"), True),
    ("supervisor", (".c", ".h", ".inc"), False),
)

FWADDR_CONST_RE = re.compile(r"pub const ([A-Za-z_][A-Za-z0-9_]*): u32 = (0[xX][0-9A-Fa-f_]+);")
FWADDR_MOD_RE = re.compile(r"^(?:pub )?mod ([A-Za-z_][A-Za-z0-9_]*) \{$")
FWADDR_REF_RE = re.compile(r"\bfwaddr::([A-Za-z_][A-Za-z0-9_]*)")
CHAOS_SYM_RE = re.compile(r"\bCHAOS_SYM_([A-Za-z0-9_]+)")
SYM_REF_RE = re.compile(r"\b(?:firmware_target::)?SYM_([A-Za-z0-9_]+)")

# 清楚的数据/槽/类指针命名（用于报告，不代替逐条取证）。
DATA_SUFFIXES = ("_SLOT", "_CLASS", "_BASE", "_COUNT", "_DESCRIPTOR", "_VECTOR")


@dataclass
class Entry:
    file: str
    line: int
    column: int
    address: str
    raw: str
    space: str
    category: str
    in_comment: bool
    in_string: bool
    context: str
    symbol_hint: str | None
    role: str
    thumb_bit: bool
    candidate: bool = True
    flags: list[str] = field(default_factory=list)
    fwaddr_alias: str | None = None
    reviewed_alias: str | None = None
    also_in: list[str] = field(default_factory=list)

    def as_json(self) -> dict:
        return {
            "file": self.file,
            "line": self.line,
            "column": self.column,
            "address": self.address,
            "raw": self.raw,
            "space": self.space,
            "category": self.category,
            "in_comment": self.in_comment,
            "in_string": self.in_string,
            "role": self.role,
            "thumb_bit": self.thumb_bit,
            "candidate": self.candidate,
            "context": self.context,
            "symbol_hint": self.symbol_hint,
            "flags": self.flags,
            "fwaddr_alias": self.fwaddr_alias,
            "reviewed_alias": self.reviewed_alias,
            "also_in": self.also_in,
        }


# ---------------------------------------------------------------------------
# 词法：把注释 / 字符串从代码里分出来
# ---------------------------------------------------------------------------


def classify_chars(text: str, lang: str) -> bytearray:
    """返回逐字符分类数组（CODE/COMMENT/STRING）。

    支持：
    * Rust `//`、可嵌套 `/* */`、`"..."`、`r#"..."#`、`b"..."`、`c"..."`、
      字符字面量与生命周期（后者按代码处理）。
    * C `//`、`/* */`、`"..."`、`'...'`（含反斜杠转义）。
    """
    n = len(text)
    kinds = bytearray(n)
    i = 0
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        if ch == "/" and nxt == "/":
            end = text.find("\n", i)
            end = n if end < 0 else end
            kinds[i:end] = b"\x01" * (end - i)
            i = end
            continue

        if ch == "/" and nxt == "*":
            depth = 1
            j = i + 2
            while j < n and depth:
                pair = text[j : j + 2]
                if pair == "/*":
                    depth += 1
                    j += 2
                elif pair == "*/":
                    depth -= 1
                    j += 2
                else:
                    j += 1
            kinds[i:j] = b"\x01" * (j - i)
            i = j
            continue

        if lang == "c" and ch == '"':
            j = _scan_quoted(text, i, '"')
            kinds[i:j] = b"\x02" * (j - i)
            i = j
            continue

        if lang == "c" and ch == "'":
            j = _scan_quoted(text, i, "'")
            kinds[i:j] = b"\x02" * (j - i)
            i = j
            continue

        if lang == "rust":
            # raw string: r"..." / r#"..."# / br##"..."## / cr"..."。
            m = re.match(r'(?:b|c)?r(#*)"', text[i:])
            if m:
                hashes = m.group(1)
                start = i
                j = i + m.end()
                closing = '"' + hashes
                k = text.find(closing, j)
                end = n if k < 0 else k + len(closing)
                kinds[start:end] = b"\x02" * (end - start)
                i = end
                continue

            # 普通字符串，以及 b"..." / c"..."。
            if ch == '"':
                j = _scan_quoted(text, i, '"')
                kinds[i:j] = b"\x02" * (j - i)
                i = j
                continue
            if ch in "bc" and nxt == '"':
                j = _scan_quoted(text, i + 1, '"')
                kinds[i:j] = b"\x02" * (j - i)
                i = j
                continue

            # 字符字面量 vs 生命周期：只在附近能找到收尾引号时才算字符。
            if ch == "'":
                j = _rust_char_end(text, i)
                if j is not None:
                    kinds[i:j] = b"\x02" * (j - i)
                    i = j
                    continue
                i += 1
                continue

        i += 1
    return kinds


def _scan_quoted(text: str, start: int, quote: str) -> int:
    n = len(text)
    j = start + 1
    while j < n:
        c = text[j]
        if c == "\\":
            j += 2
        elif c == quote:
            return j + 1
        elif c == "\n" and quote == "'":
            return j
        else:
            j += 1
    return n


def _rust_char_end(text: str, start: int) -> int | None:
    """识别 `'x'` / `'\\n'` / `'\\u{...}'`；不把生命周期 `'a` 误吞。"""
    n = len(text)
    j = start + 1
    if j >= n:
        return None
    if text[j] == "\\":
        k = text.find("'", j + 2)
        if k != -1 and k - j <= 10:
            return k + 1
        return None
    k = text.find("'", j + 1)
    if k != -1 and k - j <= 2:
        return k + 1
    return None


# ---------------------------------------------------------------------------
# 单文件扫描
# ---------------------------------------------------------------------------


def scan_text(text: str, rel: str, lang: str, prefixes: set[str]) -> list[Entry]:
    kinds = classify_chars(text, lang)
    starts = [0]
    for m in re.finditer("\n", text):
        starts.append(m.end())
    lines = text.split("\n")

    entries: list[Entry] = []
    for m in ADDR_RE.finditer(text):
        raw = m.group(0)
        digits = m.group(1).replace("_", "")
        if len(digits) != 8:
            continue
        prefix = digits[:2].lower()
        if prefix not in prefixes:
            continue
        value = int(digits, 16)
        start, end = m.start(), m.end()
        idx = bisect.bisect_right(starts, start) - 1
        line_no = idx + 1
        column = start - starts[idx] + 1
        line = lines[idx] if idx < len(lines) else ""
        kind = kinds[start] if start < len(kinds) else CODE
        in_comment = kind == COMMENT
        in_string = kind == STRING
        code_line = _code_line(text, kinds, starts[idx], line, idx, lines)
        candidate = is_address_candidate(prefix, value)
        if in_comment or in_string:
            # 注释/字符串里的地址不在代码语法里，按原文识别“transmute/const”等词。
            category = categorize(lang, line, starts[idx], start, end)
        else:
            category = categorize(lang, code_line, starts[idx], start, end)
        hint = None if (in_comment or in_string) else symbol_hint(lang, code_line)
        if in_comment:
            role = "comment"
        elif in_string:
            role = "string"
        else:
            role = detect_role(category, code_line, start - starts[idx], raw)
        flags = detect_flags(value, digits, category, code_line)
        if not candidate:
            flags.append("numeric-constant")
        entries.append(
            Entry(
                file=rel,
                line=line_no,
                column=column,
                address=f"0x{value:08X}",
                raw=raw,
                space=SPACES[prefix][0],
                category=category,
                in_comment=in_comment,
                in_string=in_string,
                context=_clip(line.strip()),
                symbol_hint=hint,
                role=role,
                thumb_bit=bool(value & 1),
                candidate=candidate,
                flags=flags,
            )
        )
    return entries


def _code_line(text: str, kinds: bytearray, line_start: int, line: str, idx: int, lines: list[str]) -> str:
    """把注释/字符串替换为空格，保留代码语法用于分类。"""
    end = line_start + len(line)
    return "".join(text[j] if kinds[j] == CODE else " " for j in range(line_start, min(end, len(text))))


def _clip(value: str, limit: int = 300) -> str:
    return value if len(value) <= limit else value[: limit - 1] + "…"


def categorize(lang: str, code_line: str, line_start: int, start: int, end: int) -> str:
    before = code_line[: max(0, start - line_start)]
    after = code_line[max(0, end - line_start) :]

    if lang != "rust" and re.match(r"\s*#\s*define\b", code_line):
        return "C macro"
    if re.search(r"\b(?:const|static)\b", before) and "=" in before:
        return "const"
    if "transmute" in before or "transmute" in code_line:
        return "transmute"
    if re.search(r"\bas\s+(?:usize|u32|u64|\*const|\*mut)\s*$", before) or re.match(
        r"\s*(?:usize|u32|u64)\b", after
    ):
        return "cast"
    if re.search(
        r"(?:\(\s*(?:uintptr_t|void\s*\*|uint32_t|unsigned\s+int|long|u32)\s*\)|P67_NATIVE\s*\(\s*)$",
        before,
    ):
        return "cast"
    return "other"


def symbol_hint(lang: str, code_line: str) -> str | None:
    m = re.search(r"#\s*define\s+([A-Za-z_][A-Za-z0-9_]*)", code_line)
    if m:
        return m.group(1)
    m = re.search(r"\b(?:const|static)\b[^=;]*?\b([A-Za-z_][A-Za-z0-9_]*)\s*(?::[^=;]+)?=", code_line)
    if m and m.group(1) not in ("u32", "u64", "usize", "int"):
        return m.group(1)
    return None


def detect_role(category: str, code_line: str, offset: int, raw: str) -> str:
    left = code_line[max(0, offset - 48) : offset]
    right = code_line[offset + len(raw) : offset + len(raw) + 12]
    window = code_line[max(0, offset - 48) : offset + len(raw) + 48]

    if re.search(r"(?:==|!=|<=|>=|<|>)", window):
        return "comparison"
    if category == "transmute" or "P67_NATIVE" in left:
        return "call"
    if re.search(r"\(\s*\*\s*(?:[A-Za-z_][A-Za-z0-9_]*\s*)?\)\s*$", left):
        return "call"
    if re.search(r"\*\s*\([^)]*\)\s*$", left) or re.search(r"=\s*$", left) and "*" in left:
        return "deref"
    if category in ("const", "C macro"):
        hint = symbol_hint("c", code_line)
        if hint and hint.upper().endswith(DATA_SUFFIXES):
            return "data-declaration"
        return "declaration"
    return "reference"


def is_address_candidate(prefix: str, value: int) -> bool:
    """`0x00` 段混着页面 key/flag/UUID/magic；低地址只有 0x0020_0000 以上才像真入口。

    这不是 ABI 判断，只是把明显不是地址的 8 位数字常量从“代码地址清单”里分出去。
    被分出去的项目仍在 JSON 的 `non_address` 数组里，可复查。
    """
    if prefix == "00":
        return value >= 0x0020_0000
    return True


def detect_flags(value: int, digits: str, category: str, code_line: str) -> list[str]:
    flags: list[str] = []
    if digits.startswith("00") and value < 0x0010_0000:
        flags.append("low-address")
    if value in (0x0C00_0000, 0x0C0C_0000):
        flags.append("flash-base")
    if re.search(r"(?:\+|-)\s*$", code_line[:200]) and value in (0x0C0C_0000,):
        flags.append("arithmetic-base")
    return flags


# ---------------------------------------------------------------------------
# 扫描范围与汇总
# ---------------------------------------------------------------------------


def discover_files(repo: Path) -> list[tuple[Path, str]]:
    seen: set[Path] = set()
    result: list[tuple[Path, str]] = []
    for rel, suffixes, recursive in SCOPES:
        base = repo / rel
        if not base.exists():
            continue
        iterator: Iterable[Path] = base.rglob("*") if recursive else base.iterdir()
        for path in iterator:
            if not path.is_file() or path.suffix not in suffixes:
                continue
            if path in seen:
                continue
            if any(part in ("target", "tests") for part in path.relative_to(repo).parts):
                continue
            seen.add(path)
            result.append((path, path.relative_to(repo).as_posix()))
    return sorted(result, key=lambda item: item[1])


def scan_repo(repo: Path, prefixes: set[str]) -> tuple[list[Entry], list[tuple[str, str]], Counter]:
    files = discover_files(repo)
    entries: list[Entry] = []
    lang_of: list[tuple[str, str]] = []
    errors: Counter = Counter()
    for path, rel in files:
        lang = "rust" if path.suffix == ".rs" else "c"
        lang_of.append((rel, lang))
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            errors[rel] += 1
            continue
        entries.extend(scan_text(text, rel, lang, prefixes))
    entries.sort(key=lambda e: (e.file, e.line, e.column, e.address))
    return entries, lang_of, errors


# ---------------------------------------------------------------------------
# 现状：fwaddr / 已核验 symbol
# ---------------------------------------------------------------------------


def parse_fwaddr(repo: Path) -> list[dict]:
    path = repo / "supervisor/src/fw_api/fwaddr.rs"
    if not path.is_file():
        return []
    result: list[dict] = []
    current = "top"
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        m = FWADDR_MOD_RE.match(line.strip())
        if m:
            current = m.group(1)
            continue
        if line.startswith("}") and current != "top":
            current = "top"
            continue
        m = FWADDR_CONST_RE.search(line)
        if m:
            name, raw = m.group(1), m.group(2)
            result.append(
                {
                    "module": current,
                    "name": name,
                    "address": int(raw.replace("_", ""), 16),
                    "address_hex": f"0x{int(raw.replace('_', ''), 16):08X}",
                    "line": line_no,
                }
            )
    return result


def load_reviewed(repo: Path) -> list[dict]:
    path = repo / "symbol/10p-3.101.043/reviewed.json"
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    records = []
    for item in data.get("symbols", []):
        value = int(str(item["address"]), 0)
        records.append(
            {
                "name": item["name"],
                "kind": item.get("kind", "?"),
                "address": value,
                "address_hex": f"0x{value:08X}",
                "level": item.get("verification_level", "?"),
            }
        )
    return records


def source_reference_stats(repo: Path, fwaddr: list[dict]) -> dict:
    fw_names = {item["name"] for item in fwaddr}
    fwaddr_refs: Counter = Counter()
    sym_refs: Counter = Counter()
    chaos_sym_refs: Counter = Counter()
    for rel, _suffix, recursive in SCOPES:
        base = repo / rel
        if not base.exists():
            continue
        iterator = base.rglob("*") if recursive else base.iterdir()
        for path in iterator:
            if not path.is_file() or path.suffix not in (".rs", ".c", ".h", ".inc"):
                continue
            if any(part in ("target", "tests") for part in path.relative_to(repo).parts):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for name in FWADDR_REF_RE.findall(text):
                fwaddr_refs[name] += 1
            for name in SYM_REF_RE.findall(text):
                sym_refs[name] += 1
            for name in CHAOS_SYM_RE.findall(text):
                chaos_sym_refs[name] += 1
    return {
        "fwaddr_refs": sum(fwaddr_refs.values()),
        "fwaddr_names_used": len(fwaddr_refs),
        "fwaddr_names_unused": sorted(fw_names - set(fwaddr_refs)),
        "sym_names_used": sorted(sym_refs),
        "sym_refs": sum(sym_refs.values()),
        "chaos_sym_names": sorted(chaos_sym_refs),
        "chaos_sym_refs": sum(chaos_sym_refs.values()),
    }


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------


def dir_of(rel: str) -> str:
    return rel.rsplit("/", 1)[0] if "/" in rel else "(root)"


def build_json(repo: Path, entries: list[Entry], files: list[tuple[str, str]], errors: Counter,
               prefixes: set[str]) -> dict:
    code = [e for e in entries if not e.in_comment and not e.in_string and e.candidate]
    non_address = [e for e in entries if not e.in_comment and not e.in_string and not e.candidate]
    comments = [e for e in entries if e.in_comment]
    strings = [e for e in entries if e.in_string]

    fwaddr = parse_fwaddr(repo)
    reviewed = load_reviewed(repo)
    fw_by_value: dict[int, list[dict]] = defaultdict(list)
    for item in fwaddr:
        fw_by_value[item["address"]].append(item)
    reviewed_by_value: dict[int, list[dict]] = defaultdict(list)
    for item in reviewed:
        reviewed_by_value[item["address"]].append(item)

    # 给代码条目补“已有名字”，并计算跨文件重复（真源自身不计）。
    by_addr_files: dict[str, set[str]] = defaultdict(set)
    for e in code:
        if e.file != "supervisor/src/fw_api/fwaddr.rs":
            by_addr_files[e.address].add(e.file)
        aliases = fw_by_value.get(int(e.address, 16))
        if aliases:
            preferred = sorted(aliases, key=lambda x: (x["module"] != "t043", x["name"]))
            e.fwaddr_alias = preferred[0]["name"]
        r_aliases = reviewed_by_value.get(int(e.address, 16))
        if r_aliases:
            e.reviewed_alias = sorted(r_aliases, key=lambda x: x["name"])[0]["name"]
    for e in code:
        others = sorted(by_addr_files[e.address] - {e.file})
        e.also_in = others

    def summarize(items: list[Entry]) -> dict:
        return {
            "count": len(items),
            "unique_addresses": len({e.address for e in items}),
            "by_space": dict(sorted(Counter(e.space for e in items).items())),
            "by_category": dict(sorted(Counter(e.category for e in items).items())),
            "by_role": dict(sorted(Counter(e.role for e in items).items())),
            "by_file": dict(sorted(Counter(e.file for e in items).items(), key=lambda kv: (-kv[1], kv[0]))),
            "by_dir": dict(sorted(Counter(dir_of(e.file) for e in items).items(),
                                key=lambda kv: (-kv[1], kv[0]))),
        }

    fw_all = [e for e in code if e.file == "supervisor/src/fw_api/fwaddr.rs"]
    duplicates = []
    for addr, fileset in sorted(by_addr_files.items()):
        if len(fileset) > 1 and not all(f == "supervisor/src/fw_api/fwaddr.rs" for f in fileset):
            duplicates.append({"address": addr, "files": sorted(fileset)})

    outside = [e for e in code if e.file != "supervisor/src/fw_api/fwaddr.rs"]

    def in_scope(e: Entry) -> str:
        if e.file.startswith("supervisor/bridge/"):
            return "B4-bridge"
        if e.file.startswith(("supervisor/corona_vendor/", "supervisor/syspatch_blur/")) or e.file == "supervisor/corona_blur.c":
            return "B5-native"
        if e.file.startswith("supervisor/src/fw_api/"):
            return "B2-fw-api"
        if e.file.startswith("supervisor/src/"):
            return "B3-business"
        return "B5-native"

    batches: Counter = Counter()
    for e in outside:
        if e.fwaddr_alias:
            batches["B1-has-fwaddr-name"] += 1
        else:
            batches[in_scope(e)] += 1

    summary = {
        "files_scanned": len(files),
        "matches_total": len(entries),
        "code": summarize(code),
        "comments": summarize(comments),
        "strings": summarize(strings),
        "non_address_count": len(non_address),
        "non_address": summarize(non_address),
        "fwaddr_file_entries": len(fw_all),
        "code_outside_fwaddr": len(outside),
        "literal_with_fwaddr_alias": sum(1 for e in outside if e.fwaddr_alias),
        "literal_with_reviewed_alias": sum(1 for e in outside if e.reviewed_alias),
        "batches": dict(sorted(batches.items())),
        "duplicate_addresses": duplicates,
    }

    return {
        "schema": TOOL_VERSION,
        "tool": "tools/fwauto/scan_raw_addresses.py",
        "scope": {
            "repo": ".",
            "scopes": [rel for rel, _s, _r in SCOPES],
            "prefixes": [f"0x{p.upper()}" for p in sorted(prefixes)],
            "excluded": ["supervisor/network", "supervisor/target", "supervisor/tests"],
            "note": "只读源码；未扫描生成物 symbol/、installer/、plugins/。",
        },
        "summary": summary,
        "source_of_truth": {
            "fwaddr": fwaddr,
            "reviewed_symbols": reviewed,
        },
        "code": [e.as_json() for e in code],
        "non_address": [e.as_json() for e in non_address],
        "comments": [e.as_json() for e in comments],
        "strings": [e.as_json() for e in strings],
    }


# ---------------------------------------------------------------------------
# Markdown 报告
# ---------------------------------------------------------------------------


def esc(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def table(headers: list[str], rows: list[list[object]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for row in rows:
        out.append("| " + " | ".join(esc(v) for v in row) + " |")
    return "\n".join(out)


def top(counter: dict[str, int], limit: int = 15) -> list[list[object]]:
    return [[k, v] for k, v in list(counter.items())[:limit]]


def build_markdown(data: dict, repo: Path) -> str:
    summary = data["summary"]
    code = data["code"]
    non_address = data.get("non_address", [])
    comments = data["comments"]
    strings = data["strings"]
    fwaddr = data["source_of_truth"]["fwaddr"]
    reviewed = data["source_of_truth"]["reviewed_symbols"]
    refs = data["source_of_truth"].get("references", {})

    fwaddr_file = "supervisor/src/fw_api/fwaddr.rs"
    outside = [e for e in code if e["file"] != fwaddr_file]
    code_addrs = {e["address"] for e in code}
    comment_addrs = {e["address"] for e in comments}
    comment_only = comment_addrs - code_addrs

    fwaddr_real = [item for item in fwaddr if item["module"] != "p65_style"]
    fwaddr_addrs = {item["address_hex"] for item in fwaddr_real}
    reviewed_addrs = {item["address_hex"] for item in reviewed}
    fwaddr_in_reviewed = fwaddr_addrs & reviewed_addrs
    same_name = 0
    reviewed_by_value: dict[str, list[dict]] = defaultdict(list)
    for item in reviewed:
        reviewed_by_value[item["address_hex"]].append(item)
    for item in fwaddr_real:
        names = {r["name"].upper() for r in reviewed_by_value.get(item["address_hex"], [])}
        if item["name"] in names:
            same_name += 1

    fw_modules = Counter(item["module"] for item in fwaddr)
    fw_style = [item for item in fwaddr if item["module"] == "p65_style"]
    fw_data = [item for item in fwaddr if item["name"].endswith(DATA_SUFFIXES)]
    reviewed_kinds = Counter(item["kind"] for item in reviewed)
    reviewed_unique = len({item["address_hex"] for item in reviewed})

    call_entries = [e for e in outside if e["role"] == "call"]
    macro_entries = [e for e in outside if e["category"] == "C macro"]
    table_entries = [e for e in outside if e["role"] in ("reference",) and e["category"] == "other"]
    alias_entries = [e for e in outside if e["fwaddr_alias"]]
    reviewed_hits = [e for e in outside if e["reviewed_alias"]]
    call_by_file = Counter(e["file"] for e in call_entries)
    macro_by_file = Counter(e["file"] for e in macro_entries)
    total_by_file = Counter(e["file"] for e in outside)

    lines: list[str] = []
    add = lines.append
    add("# 裸固件地址盘点（N-01）")
    add("")
    add("> 目标：为 Chaos Symbol ABI / N-02 统一符号表摸清“还有多少地址是裸字面量、在哪些文件、"
        "哪些只是注释里的历史证据”。")
    add("> 本报告由 `tools/fwauto/scan_raw_addresses.py` 生成；只读源码，不修改 `supervisor/src`。")
    add("> 完整逐条明细（含上下文/行号/列号）在 `tools/fwauto/out/raw-addresses.json`；本页只保留结论与 Top。")
    add("")
    add("## 1. 结论")
    add("")
    add(f"- 扫描 **{summary['files_scanned']}** 个源文件；代码裸地址 **{summary['code']['count']}** 条"
        f"（去重 **{summary['code']['unique_addresses']}** 个地址），注释地址 **{summary['comments']['count']}** 条"
        f"（去重 **{summary['comments']['unique_addresses']}** 个），字符串地址 **{summary['strings']['count']}** 条。")
    add(f"- `fwaddr.rs` 自身有 **{summary['fwaddr_file_entries']}** 条地址（真源，不算待迁移）；"
        f"真源之外还有 **{summary['code_outside_fwaddr']}** 条。")
    add(f"- 真源之外：**{len(call_entries)}** 条是函数调用点（`transmute`/函数指针 cast/P67_NATIVE），"
        f"**{len(macro_entries)}** 条是 C 宏，其余多是样式/类/槽数据表。")
    add(f"- 其中 **{summary['literal_with_fwaddr_alias']}** 条已有 `fwaddr` 名字可机械替换，"
        f"**{summary['literal_with_reviewed_alias']}** 条能在 `reviewed.json` 找到同值已核验符号；"
        "剩下需要先立名字、补证据。")
    add(f"- **两套地址表没有合并**：`fwaddr` 与 `reviewed.json` 同值地址只有 **{len(fwaddr_in_reviewed)}** 个，"
        f"其中同名仅 **{same_name}** 个；`reviewed.json` 的 128 个函数入口绝大多数不在 `fwaddr` 里。")
    add(f"- 注释里有 **{len(comment_only)}** 个地址只出现在注释（历史/反汇编证据），不参与编译；"
        "报告只做索引，不当调用目标。")
    add("")

    add("## 2. 复现")
    add("")
    add("在仓库根目录（`projects/Chaos-Module`）执行：")
    add("")
    add("```bash")
    add("python3 tools/fwauto/scan_raw_addresses.py")
    add("# 显式参数：")
    add("python3 tools/fwauto/scan_raw_addresses.py \\")
    add("  --repo . \\")
    add("  --json tools/fwauto/out/raw-addresses.json \\")
    add("  --md docs/RAW-ADDRESS-INVENTORY.md")
    add("```")
    add("")
    add("Windows 下若 `python3` 不在 PATH，用任意 Python 3.10+ 解释器执行同一脚本；只用标准库。"
        "本次实际使用 Python 3.12（`python.exe`）。")
    add("")
    add(table(
        ["范围", "后缀", "说明"],
        [
            ["`supervisor/src/`", ".rs", "主模块 Rust 业务代码"],
            ["`supervisor/bridge/`", ".c/.h/.inc", "C 连接/文件桥"],
            ["`supervisor/corona_vendor/`", ".c/.h/.inc", "Corona 原生 hook 源码"],
            ["`supervisor/syspatch_blur/`", ".c/.h", "模糊补丁原生代码"],
            ["`supervisor/` 根目录", ".c/.h/.inc", "corona_blur.c 与共享头"],
            ["排除", "—", "`supervisor/network`（第三方 lwIP）、`supervisor/target`（构建产物）、"
                          "`supervisor/tests`（测试夹具）、`symbol/`（生成物）"],
        ],
    ))
    add("")
    add("地址空间判定沿用 `supervisor/src/mem.rs::plausible_ptr`：")
    add("")
    add(table(
        ["前缀", "空间", "含义"],
        [[f"`0x{p.upper()}`", SPACES[p][0], SPACES[p][1]] for p in ("0c", "1c", "2c", "20", "00")],
    ))
    add("")
    add("只收 8 位十六进制常量（允许 `0x0C58_8629` 这种下划线分组）。"
        f"另有 **{len(non_address)}** 条 `0x00` 低值数字常量（页面 key/flag/UUID/magic，如 "
        f"`0x00010000`、`0x0014_0001`）被分到 JSON 的 `non_address`，不进代码地址清单；"
        "原因是它们在 `0x0020_0000` 以下，不像 SRAM 真身入口。")
    add("")

    add("## 3. 统计")
    add("")
    add("### 3.1 代码 vs 注释 vs 字符串")
    add("")
    add(table(
        ["分类", "条数", "去重地址", "是否参与编译"],
        [
            ["代码", summary["code"]["count"], summary["code"]["unique_addresses"], "是"],
            ["注释", summary["comments"]["count"], summary["comments"]["unique_addresses"], "否"],
            ["字符串", summary["strings"]["count"], summary["strings"]["unique_addresses"], "否（日志/提示文本）"],
            ["代码外低值常量", summary["non_address_count"], summary["non_address"]["unique_addresses"], "否（已分流）"],
        ],
    ))
    add("")
    add("### 3.2 代码地址的空间与写法")
    add("")
    add(table(["地址空间", "条数"], [[k, v] for k, v in summary["code"]["by_space"].items()]))
    add("")
    add(table(["类别", "代码条数", "说明"],
               [
                   ["`transmute`", summary["code"]["by_category"].get("transmute", 0), "函数指针转换，优先迁移"],
                   ["`C macro`", summary["code"]["by_category"].get("C macro", 0), "C `#define`，bridge/native"],
                   ["`const`", summary["code"]["by_category"].get("const", 0), "Rust/C 常量声明"],
                   ["`cast`", summary["code"]["by_category"].get("cast", 0), "`as usize` / `(uintptr_t)` / P67_NATIVE"],
                   ["`other`", summary["code"]["by_category"].get("other", 0), "数据表元素、比较/边界、普通引用"],
               ]))
    add("")
    add("### 3.3 目录 Top（代码，含真源）")
    add("")
    add(table(["目录", "条数"], [[k, v] for k, v in list(summary["code"]["by_dir"].items())[:12]]))
    add("")
    add("### 3.4 文件 Top（代码，含真源）")
    add("")
    add(table(["文件", "条数"], [[f"`{f}`", n] for f, n in list(summary["code"]["by_file"].items())[:20]]))
    add("")
    add("### 3.5 注释 Top")
    add("")
    add(table(["文件", "注释条数"], [[f"`{f}`", n] for f, n in list(summary["comments"]["by_file"].items())[:12]]))
    add("")

    add("## 4. Top 风险文件与代表性条目")
    add("")
    add("### 4.1 函数入口调用点（按文件）")
    add("")
    add("这是最该先迁的一类：调用点直接 `transmute(0x...)` 或把常量 cast 成函数指针，"
        "地址错一位/目标切错就崩。")
    add("")
    add(table(["文件", "调用点", "该文件代码总数", "C 宏"],
               [[f"`{f}`", n, total_by_file.get(f, 0), macro_by_file.get(f, 0)] for f, n in call_by_file.most_common(15)]))
    add("")
    add("### 4.2 C 宏（按文件）")
    add("")
    add(table(["文件", "C 宏数"],
               [[f"`{f}`", n] for f, n in macro_by_file.most_common(12)]))
    add("")
    add("C 侧最典型的是 `supervisor/bridge/chaos_io.c` 的 13 个 `#define FW_*`（`FW_OPEN`…`FW_ERRNO`），"
        "以及 `corona_vendor/include/resource_hook_target.h` 的 146 个 `RH_FW_*`。"
        "它们没有使用 `symbol/10p-3.101.043/firmware.h`，与 Rust 的 `fwaddr` 各写一遍。")
    add("")
    add("### 4.3 数据表/槽地址大文件（不是函数入口，机械但量大）")
    add("")
    top_tables = Counter(e["file"] for e in table_entries)
    add(table(["文件", "表内地址数", "性质"],
               [[f"`{f}`", n, "样式对象表" if "font_apply" in f else
                 "native 槽/类/字符串表" if "corona_vendor" in f else "数据/槽常量"]
                for f, n in top_tables.most_common(8)]))
    add("")
    add("`supervisor/src/font_apply.rs` 的 229 条（其中 228 条归为 `other/reference`）集中在 "
        "`EXTRA_STYLES` 与 132 条样式表；它们是 RAM 样式对象地址，不是可调用函数。"
        "这类表应进符号表的 `data`/`slot`，不要加 Thumb bit。")
    add("")
    add("### 4.4 已有 `fwaddr` 名字、只差替换的条目")
    add("")
    if alias_entries:
        add(table(["位置", "地址", "现有名字", "类别"],
                   [[f"`{e['file']}`:{e['line']}", f"`{e['address']}`",
                     f"`fwaddr::{e['fwaddr_alias']}`", e["category"]] for e in alias_entries[:30]]))
        if len(alias_entries) > 30:
            add("")
            add(f"（仅列前 30 条；其余 {len(alias_entries) - 30} 条见 JSON 的 `fwaddr_alias` 字段。）")
    else:
        add("（没有。）")
    add("")
    add("### 4.5 已能在 `reviewed.json` 找到同值符号的调用点（示例）")
    add("")
    if reviewed_hits:
        add(table(["位置", "地址", "reviewed 符号", "上下文"],
                   [[f"`{e['file']}`:{e['line']}", f"`{e['address']}`", f"`{e['reviewed_alias']}`",
                     _clip_for_report(e["context"])] for e in reviewed_hits[:15]]))
        add("")
        add(f"（共 {len(reviewed_hits)} 条；只表示地址同值，原型/结构仍需按目标核对。）")
    else:
        add("（没有。）")
    add("")

    add("## 5. 注释里的历史地址")
    add("")
    add(f"注释地址 **{summary['comments']['count']}** 条，其中 **{len(comment_only)}** 个地址只存在于注释，"
        "不参与编译；可作为 N-02 的 evidence，但不能直接当调用目标。")
    add("")
    addr_counts = Counter(e["address"] for e in comments)
    rows = []
    for addr, count in addr_counts.most_common(10):
        sample = next(e for e in comments if e["address"] == addr)
        rows.append([f"`{addr}`", count, f"`{sample['file']}`:{sample['line']}", _clip_for_report(sample["context"])])
    add(table(["地址", "出现次数", "示例位置", "上下文"], rows))
    add("")
    add("注释最集中的是 `gfx.rs`（129 条）、`font_apply.rs`（109 条）、`sys.rs`（92 条）和 "
        "`fwaddr.rs` 的取证段落；这些注释解释了“为什么是这个地址”，迁移时应随表一起保留，不要删。")
    add("")

    add("## 6. 现状判断")
    add("")
    add("### 6.1 已经走名字的")
    add("")
    add(f"- `supervisor/src/fw_api/fwaddr.rs` 按目标分三段：t043 **{fw_modules.get('t043', 0)}** 条、"
        f"tp65 **{fw_modules.get('tp65', 0)}** 条、p65_style **{fw_modules.get('p65_style', 0)}** 条。"
        f"p65_style 是样式属性号（`0x01`…`0x5A`），不是地址；真源地址共 **{len(fwaddr_real)}** 条"
        f"（另有 {len(fw_style)} 条样式属性号）。")
    add(f"- 源码里 `fwaddr::` 被引用 **{refs.get('fwaddr_refs', 0)}** 次，覆盖 **{refs.get('fwaddr_names_used', 0)}** 个常量名；"
        f"`fwaddr` 自身有 **{len(fwaddr) - refs.get('fwaddr_names_used', 0)}** 个名字暂未被引用"
        "（`#![allow(dead_code)]` 的对照表/预留锚点）。")
    add(f"- 构建期生成绑定：`symbol/10p-3.101.043/reviewed.json` 有 **{len(reviewed)}** 条记录"
        f"（{', '.join(f'{k} {v}' for k, v in sorted(reviewed_kinds.items()))}，去重 **{reviewed_unique}** 个地址）。"
        f"supervisor 按名字消费的只有启动链 6 个 `FW_*` 和 `plugin_live.rs` 的 "
        f"**{len(refs.get('sym_names_used', []))}** 个 `SYM_*`；`CHAOS_SYM_*` 在源码里出现 "
        f"**{refs.get('chaos_sym_refs', 0)}** 次——生成的 C 头文件目前没人用。")
    add("- `symbol/README.md` 的“128 条核验导出”指的是 128 个 function；加上 6 个 global、"
        "2 个 string 才是 reviewed.json 的 136 条。它是符号资料，不是 ABI 全覆盖。")
    add("- `tools/firmware_symbols.py` 已经是“符号表生成器”的雏形：只导出 `reviewed.json` 里"
        "通过审批的记录，用 AP SHA-256 拒绝跨固件复用，函数强制 Thumb bit、global/data/string 原样；"
        "当前完整构建只放行 `10p-3.101.043`，并要求 6 个启动绑定齐全。"
        "但它生成的 `firmware.rs`/`firmware.h` 没有接进 `fwaddr` 和 bridge，"
        "所以现在仍是“生成器 + 手写表”两套。")
    add("")
    add("### 6.2 还是裸地址的")
    add("")
    add(f"- 真源之外 **{len(outside)}** 条：按类别 "
        f"{'、'.join(f'{k} {v}' for k, v in summary['code']['by_category'].items())}。")
    add(f"- `supervisor/src/fw_api/*` **{summary['batches'].get('B2-fw-api', 0)}** 条，业务 Rust "
        f"**{summary['batches'].get('B3-business', 0)}** 条，bridge **{summary['batches'].get('B4-bridge', 0)}** 条，"
        f"native hook **{summary['batches'].get('B5-native', 0)}** 条。")
    add("- `fwaddr` 与 `reviewed.json` 只在 11 个地址上重合、同名 5 个；`fwaddr` 有 "
        f"**{len(fwaddr_addrs - reviewed_addrs)}** 个地址在 reviewed 里没有同值记录。"
        "这说明现在不是“一份表两种语言”，而是“两套表各自演进”。")
    add("")
    add("### 6.3 数据/槽/结构偏移，不是函数入口")
    add("")
    slots = [item for item in fw_data if item["name"].endswith("_SLOT")]
    classes = [item for item in fw_data if item["name"].endswith("_CLASS")]
    add(f"- `_SLOT`（RAM 槽地址）{len(slots)} 个："
        + "、".join(f"`{i['name']}`" for i in slots) + "。")
    add(f"- `_CLASS`（类描述符指针）{len(classes)} 个："
        + "、".join(f"`{i['name']}`" for i in classes) + "。")
    add("- `SCREEN_DIMMER_TIMEOUT`（`0x2013_F43C`）、`SCREEN_TOUCH_PALM`（`0x2013_F43A`）、"
        "`VIBRATION_MUTED`（`0x2011_942E`）是屏幕服务/震动开关的**字段地址**，`fw_api/sys.rs` 用 "
        "`read_volatile`/`write_volatile` 读写；`APP_RETURN_HOME_SLOT` 是取回调的槽。")
    add("- `p65_style` 的 15 个是**样式属性号**，既不是地址也不是槽；N-02 要单列 `style_prop`。")
    add("- 这些在符号表里必须标 `data`/`slot`/`class`/`field`，不能一律 `function`；"
        "否则会错误地给数据地址 `|1`，或按函数原型调用。")
    add("")

    add("## 7. 建议迁移批次")
    add("")
    add(table(
        ["批次", "范围", "条数", "动作", "放行条件"],
        [
            ["B0", "`fwaddr.rs`（真源）", summary["fwaddr_file_entries"],
             "不动；补注释/证据，作为其余批次的名字来源", "`assert!` 与目标开关保持"],
            ["B1", "真源之外、已有 `fwaddr` 别名", summary["batches"].get("B1-has-fwaddr-name", 0),
             "字面量换 `fwaddr::NAME`；C 侧换生成头", "逐个确认 bit0/类型；构建通过"],
            ["B2", "`supervisor/src/fw_api/*` 其余", summary["batches"].get("B2-fw-api", 0),
             "先补 `fwaddr` 名字，再替换；优先 `transmute`", "地址/原型/等级进表"],
            ["B3", "`supervisor/src/*` 业务模块", summary["batches"].get("B3-business", 0),
             "按 B2 规则；禁止业务层直接 `transmute`", "`fw_api` 包装先行"],
            ["B4", "`supervisor/bridge/*`", summary["batches"].get("B4-bridge", 0),
             "`#define FW_*` 改 `CHAOS_SYM_*` / `firmware.h`", "C 编译 + ABI 探针"],
            ["B5", "`corona_vendor` / `syspatch_blur`", summary["batches"].get("B5-native", 0),
             "native hook 地址进表；带目标门控", "反编译证据 + 真机/模拟器"],
            ["B6", "注释/字符串", summary["comments"]["count"] + summary["strings"]["count"],
             "只归档为 evidence，不改代码", "无"],
        ],
    ))
    add("")
    add("顺序建议：B1（机械、可验证）→ B2/B3 把 `fw_api` 的 `transmute` 清零 → B4/B5 等 Link/符号表接口稳定后再做。"
        "每批独立提交、独立回滚；不要和 `chaos_link.ko` 拆分混在一起。")
    add("")

    add("## 8. 下一步 N-02：统一符号表字段建议")
    add("")
    add("把 `symbol/<target>/reviewed.json`、`fwaddr.rs`、C 宏合并成一张带目标维度的表，生成 Rust/C 两份绑定。"
        "最小字段：")
    add("")
    add(table(
        ["字段", "类型", "说明"],
        [
            ["`name`", "string", "稳定符号名（大写下划线；与旧名/别名分开）"],
            ["`kind`", "enum", "`function` / `data` / `slot` / `class` / `field` / `style_prop` / `range_const` / `string`"],
            ["`signature`", "string", "C 原型或 `u32`/`[u8; N]`；函数必须写参数与返回"],
            ["`address`", "u32", "运行期 VA；函数保留 Thumb bit（bit0=1）并显式标注"],
            ["`section`", "enum", "`text` / `psram-alias` / `rodata-alias` / `sram` / `sram-low` / `n/a`"],
            ["`evidence`", "object", "证据 id、来源文件/反汇编地址、验证等级、审批状态"],
            ["`adapter`", "enum", "`fwaddr` / `firmware_target` / `bridge-c` / `native-hook` / `none`"],
            ["`target`", "string", "`10p-3.101.043` 等；一符号一条，不跨目标复用"],
            ["`aliases`", "string[]", "旧名/固件符号名（如 `init_buffer`）"],
            ["`status`", "enum", "`reviewed` / `probe-required` / `forbidden` / `deprecated`"],
        ],
    ))
    add("")
    add("示例：")
    add("")
    add("```json")
    add(json.dumps({
        "name": "APP_LAUNCHER_ADD",
        "kind": "function",
        "signature": "int app_launcher_add(uint32_t app_id)",
        "address": "0x0C513A45",
        "section": "text",
        "target": "10p-3.101.043",
        "evidence": {
            "level": "STATIC_RECOVERED",
            "source": "fwaddr.rs t043; reviewed.json aliases app_launcher_add/chaos_init_buffer",
            "disasm": "0x0C513A45",
        },
        "adapter": "fwaddr",
        "aliases": ["app_launcher_add", "chaos_init_buffer"],
        "status": "reviewed",
    }, ensure_ascii=False, indent=2))
    add("```")
    add("")
    add("生成器按 `kind` 决定是否 `|1`：`function` 强制 Thumb bit，`data`/`slot`/`class`/`field` 原样。"
        "这样 N-01 的清单可以直接当 N-02 的输入。")
    add("")

    add("## 9. 误报与边界")
    add("")
    low = [e for e in non_address if "numeric-constant" in e["flags"]]
    base = [e for e in code if "flash-base" in e["flags"]]
    add(f"- **`0x00` 段低值**：{len(low)} 条 8 位常量被分流到 `non_address`（页面 key/flag/UUID/magic，"
        "如 `0x00010000`、`0x0014_0001`、`0x00014A10`）；它们不是 SRAM 入口。")
    add("- **地址算术**：`0x004C_7ED0 + 0x0C0C_0000 + 1` 会拆成两个常量；"
        f"`0x0C0C_0000`/`0x0C00_0000` 被标 `flash-base`（{len(base)} 条），是基址不是入口。")
    add("- **比较/边界常量**：`>= 0x20000000`、`<= 0x2400FFFF` 是地址空间门限，角色 `comparison`，不是可调用地址。")
    add("- **注释 vs 代码**：按逐字符词法区分 `//`、`/* */`（Rust 支持嵌套）和字符串；注释地址只进 `comments` 数组，"
        "不会混进代码清单。")
    add("- **字符串**：日志/错误文本里的地址单独放 `strings`；本次为 0 条。")
    add("- **没有扫描**：`symbol/*` 生成物、`installer/`、`plugins/`、`supervisor/network`、`supervisor/tests`。"
        "这些要么是生成结果，要么不是固件 ABI 面。")
    add("- **Thumb bit**：扫描不自动 `|1`，只给 `thumb_bit` 原值；是否强制由 N-02 的 `kind` 决定。")
    add("- **静态扫描不证明可调用**：命中只说明源码写了这个数，不代表当前固件/结构下安全；"
        "迁移前仍要按 `fwaddr.rs` 头部规则补独立证据。")
    add("")
    return "\n".join(lines) + "\n"


def _clip_for_report(value: str, limit: int = 90) -> str:
    return value if len(value) <= limit else value[: limit - 1] + "…"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2],
                        help="仓库根目录（默认按脚本位置推断）")
    parser.add_argument("--json", type=Path, default=None, help="JSON 输出路径")
    parser.add_argument("--md", type=Path, default=None, help="Markdown 报告路径")
    parser.add_argument("--prefixes", default=",".join(DEFAULT_PREFIXES),
                        help="地址前缀，逗号分隔（默认 0C,1C,20,00,2C）")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    repo = args.repo.expanduser().resolve()
    if not (repo / "supervisor").is_dir():
        parser.error(f"不是 Chaos-Module 仓库根目录（找不到 supervisor/）：{repo}")

    prefixes = set()
    for part in args.prefixes.split(","):
        part = part.strip().lower()
        if not part:
            continue
        while part.startswith("0x"):
            part = part[2:]
        prefixes.add(part)
    bad = prefixes - set(SPACES)
    if bad:
        parser.error(f"未知地址前缀：{', '.join(sorted(bad))}（支持 {', '.join(SPACES)}）")

    entries, files, errors = scan_repo(repo, prefixes)
    data = build_json(repo, entries, files, errors, prefixes)
    refs = source_reference_stats(repo, data["source_of_truth"]["fwaddr"])
    data["source_of_truth"]["references"] = refs

    json_path = args.json or repo / "tools/fwauto/out/raw-addresses.json"
    md_path = args.md or repo / "docs/RAW-ADDRESS-INVENTORY.md"
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(build_markdown(data, repo), encoding="utf-8")

    if not args.quiet:
        summary = data["summary"]
        print(f"files={summary['files_scanned']} code={summary['code']['count']} "
              f"comments={summary['comments']['count']} strings={summary['strings']['count']} "
              f"outside_fwaddr={summary['code_outside_fwaddr']}")
        print(f"json={json_path}")
        print(f"md={md_path}")
        if errors:
            print(f"read_errors={dict(errors)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

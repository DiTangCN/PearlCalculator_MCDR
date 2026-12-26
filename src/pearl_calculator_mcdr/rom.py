"""ROM 位串的生成。

一门炮的 ROM 是一串开关，每个开关对应一个 TNT 挡位（红组/蓝组）
或打角器的一根线（2 位决定方向）。计算器算出来的是"红 N 蓝 M 朝某方向"，
这里负责把它翻译成这门炮实际要拨的那串 0/1。

顺序因炮而异，所以顺序存在炮定义里（RomLayout.layout + 各自的挡位列表）。
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

from .cannon_data import CannonError, RomLayout, WeakLoadRom


def decompose(count: int, values: Sequence[int]) -> Optional[List[int]]:
    """把 TNT 数量拆成若干挡位之和，返回用到的下标（升序）。

    用动态规划而不是贪心：挡位表里不保证"大的一定能凑出来"，
    比如 4/3/1 想凑 6，贪心会先拿 4 然后失败。DP 同时保证用的位数最少，
    位数相同时优先用靠前（通常也是更大）的挡位，和人工摆放的习惯一致。
    """
    if count < 0:
        return None
    if count == 0:
        return []

    # dp[s] = (位数, 下标元组)，只保留每个和的最优解
    dp: dict[int, Tuple[int, Tuple[int, ...]]] = {0: (0, ())}
    for idx, v in enumerate(values):
        if v <= 0:
            continue
        # 倒序更新，保证同一挡位只用一次
        for s in sorted([k for k in dp if k + v <= count], reverse=True):
            bits, idxs = dp[s]
            cand = (bits + 1, idxs + (idx,))
            old = dp.get(s + v)
            if old is None or cand[0] < old[0] or (cand[0] == old[0] and cand[1] < old[1]):
                dp[s + v] = cand

    hit = dp.get(count)
    return list(hit[1]) if hit else None


class RomResult:
    """一次生成的完整结果，既给聊天栏渲染，也给日志/复制用。"""

    def __init__(self, sections: List[Tuple[str, List[int], List[int], str]],
                 direction: str, red: int, blue: int, vertical: int):
        # sections: [(段名, 挡位值列表, 每位的 0/1, 该段拼好的字符串)]
        self.sections = sections
        self.direction = direction
        self.red = red
        self.blue = blue
        self.vertical = vertical

    @property
    def flat(self) -> str:
        return "".join(s[3] for s in self.sections)

    @property
    def grouped(self) -> str:
        return " ".join(s[3] for s in self.sections)

    def section(self, name: str):
        for s in self.sections:
            if s[0] == name:
                return s
        return None


class WeakRomResult:
    """弱加载炮的实物 ROM 输出：一柱两层，按物理柱序报告上下层每一位。

    与旧 RomResult 不同，弱加载同时有标准位、方向位和倍率位，红蓝各自用
    同一套权重的两层分别解码。这里保留算法给聊天栏和脚本的全部审计信息。
    """

    is_weak = True

    def __init__(self, rom, red: int, blue: int, direction: str, vertical: int,
                 columns: List[dict], choices: Dict[str, dict]):
        self.rom = rom
        self.red = red
        self.blue = blue
        self.direction = direction
        self.vertical = vertical
        self.columns = columns
        self.choices = choices

    def _bits(self, key: str) -> str:
        return "".join(str(c[key]) for c in self.columns)

    @property
    def red_bits(self) -> str:
        """红色层（上层或下层由 rom.upper 指定）按物理柱序的位串。"""
        return self._bits("red_bit")

    @property
    def blue_bits(self) -> str:
        return self._bits("blue_bit")

    @property
    def upper_bits(self) -> str:
        return self._bits("upper_bit")

    @property
    def lower_bits(self) -> str:
        return self._bits("lower_bit")

    @property
    def flat(self) -> str:
        """整体复制用：先上层从左到右，再下层从左到右。"""
        return self.upper_bits + self.lower_bits

    @property
    def grouped(self) -> str:
        return self.upper_bits + " " + self.lower_bits

    def section(self, name: str):
        return None

    def column(self, number: int):
        for col in self.columns:
            if col["number"] == number:
                return col
        return None


def _select_weak_color(rom: WeakLoadRom, color: str, target: int, label: str) -> dict:
    """复现上游的两阶段稳定贪心：先倍率位，再用标准位补齐整数余数。"""
    multiplier_cols = [(i, c) for i, c in enumerate(rom.columns) if c["role"] == "multiplier"]
    standard_cols = [(i, c) for i, c in enumerate(rom.columns) if c["role"] == "standard"]
    remaining = target
    picked_mult = []
    mult_total = 0
    # sorted 是稳定的；并列权重先选物理柱序靠前的列，与上游降序稳定排序一致。
    for i, col in sorted(multiplier_cols, key=lambda pair: -(pair[1][color] * rom.factor)):
        cost = col[color] * rom.factor
        if remaining >= cost:
            remaining -= cost
            mult_total += cost
            picked_mult.append({"column_index": i, "column": col["number"], "weight": col[color], "tnt": cost})
    before_standard = remaining
    picked_std = []
    std_total = 0
    for i, col in sorted(standard_cols, key=lambda pair: -pair[1][color]):
        weight = col[color]
        if remaining >= weight:
            remaining -= weight
            std_total += weight
            picked_std.append({"column_index": i, "column": col["number"], "weight": weight, "tnt": weight})
    if remaining != 0:
        raise CannonError(
            f"{label}组 {target} 无法用 weak_rom 的两阶段挡位精确表示："
            f"倍率位抵扣 {mult_total} 后余 {before_standard}，标准位再抵扣 {std_total}，仍差 {remaining}"
            "（请检查倍率因子/权重，或该颜色是否超出这组 ROM 的容量）"
        )
    if mult_total + std_total != target:
        raise CannonError(f"{label}组 {target} 的弱加载位贡献核对不一致（内部错误）")
    return {
        "multiplier": picked_mult,
        "standard": picked_std,
        "multiplier_total": mult_total,
        "standard_total": std_total,
        "remainder": 0,
    }


def _build_weak(rom: WeakLoadRom, red: int, blue: int, direction: str,
                vertical: int = 0) -> WeakRomResult:
    for value, label in ((red, "红"), (blue, "蓝")):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise CannonError(f"{label}组 TNT 必须是非负整数，收到 {value!r}")
    if direction not in rom.directions:
        raise CannonError(f"weak_rom 没有方向 {direction!r}；可用：{', '.join(rom.directions)}")

    choices = {
        "red": _select_weak_color(rom, "red", red, "红"),
        "blue": _select_weak_color(rom, "blue", blue, "蓝"),
    }
    picked = {
        color: {
            "multiplier": {item["column_index"] for item in choices[color]["multiplier"]},
            "standard": {item["column_index"] for item in choices[color]["standard"]},
        }
        for color in ("red", "blue")
    }
    direction_bits = rom.directions[direction]
    direction_index = 0
    columns: List[dict] = []
    for i, col in enumerate(rom.columns):
        entry = {"number": col["number"], "role": col["role"], "label": col.get("label", "")}
        if col["role"] == "direction":
            for color in ("red", "blue"):
                entry[color + "_bit"] = int(direction_bits[color][direction_index])
                entry[color + "_weight"] = None
                entry[color + "_tnt"] = 0
            direction_index += 1
        else:
            is_multiplier = col["role"] == "multiplier"
            for color in ("red", "blue"):
                active = i in picked[color][col["role"]]
                entry[color + "_bit"] = 1 if active else 0
                entry[color + "_weight"] = col[color]
                entry[color + "_tnt"] = (col[color] * rom.factor if is_multiplier else col[color]) if active else 0
        entry["upper_bit"] = entry[rom.upper + "_bit"]
        entry["lower_bit"] = entry[rom.lower + "_bit"]
        columns.append(entry)
    return WeakRomResult(rom, red, blue, direction, vertical, columns, choices)

def build(rom: RomLayout, red: int, blue: int, direction: str,
          vertical: int = 0) -> RomResult:
    """生成 ROM 位串。凑不出精确数量、或需要竖组时抛 CannonError。"""
    # 求解器有三维分支（竖组），但 ROM 目前没有竖组那几位的定义。
    # 宁可明确报错，也不要悄悄少拼几位让人照着错位串去摆。
    if vertical:
        raise CannonError("竖组 TNT（三维矢量炮）暂不支持编码到 ROM")
    if isinstance(rom, WeakLoadRom):
        return _build_weak(rom, red, blue, direction, vertical)

    red_idx = decompose(red, rom.red_values) if "red" in rom.layout else []
    blue_idx = decompose(blue, rom.blue_values) if "blue" in rom.layout else []

    if red_idx is None:
        raise CannonError(
            f"红组 {red} 用挡位 {rom.red_values} 凑不出来（检查炮定义的 rom.red）"
        )
    if blue_idx is None:
        raise CannonError(
            f"蓝组 {blue} 用挡位 {rom.blue_values} 凑不出来（检查炮定义的 rom.blue）"
        )

    sections: List[Tuple[str, List[int], List[int], str]] = []
    for name in rom.layout:
        if name == "blue":
            values = list(rom.blue_values)
            bits = [1 if i in set(blue_idx) else 0 for i in range(len(values))]
        elif name == "red":
            values = list(rom.red_values)
            bits = [1 if i in set(red_idx) else 0 for i in range(len(values))]
        else:
            angle = rom.angle_bits_for(direction)
            sections.append(("angle", [], [int(angle[0]), int(angle[1])], angle))
            continue
        sections.append((name, values, bits, "".join(str(b) for b in bits)))

    return RomResult(sections, direction, red, blue, vertical)


def decomposition_text(count: int, values: Sequence[int]) -> str:
    """把 "21" 写成 "20+1"，让人一眼看出拨了哪几个挡位。

    按挡位从大到小排，和人工摆放的习惯一致（先看大挡位）。
    """
    idx = decompose(count, values)
    if not idx:
        return "0" if count == 0 else str(count)
    return "+".join(str(v) for v in sorted((values[i] for i in idx), reverse=True))

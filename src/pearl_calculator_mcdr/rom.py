"""ROM 位串的生成。

一门炮的 ROM 是一串开关，每个开关对应一个 TNT 挡位（红组/蓝组）
或打角器的一根线（2 位决定方向）。计算器算出来的是"红 N 蓝 M 朝某方向"，
这里负责把它翻译成这门炮实际要拨的那串 0/1。

顺序因炮而异，所以顺序存在炮定义里（RomLayout.layout + 各自的挡位列表）。
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from .cannon_data import CannonError, RomLayout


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


def build(rom: RomLayout, red: int, blue: int, direction: str,
          vertical: int = 0) -> RomResult:
    """生成 ROM 位串。凑不出精确数量、或需要竖组时抛 CannonError。"""
    # 求解器有三维分支（竖组），但 ROM 目前没有竖组那几位的定义。
    # 宁可明确报错，也不要悄悄少拼几位让人照着错位串去摆。
    if vertical:
        raise CannonError("竖组 TNT（三维矢量炮）暂不支持编码到 ROM")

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

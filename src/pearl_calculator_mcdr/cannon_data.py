"""珍珠炮配置的加载与校验。

运维把文件丢进 config/pearl_calculator_mcdr/cannons/ 目录，有两种用法：
1. 只有一份计算器导出的配置 JSON（PearlCalculatorRS 的 "导出配置" / 分享码解出来的那份）：
   若它内嵌了 Bit 模板（SideMode/RedValues/DirectionMasks/IsRedArrowCenter），
   且 ROM 是有序对称的，可直接作为一门炮加载，炮名取文件名。
2. 一份"炮定义" JSON 指向计算器配置，并补充珍珠 x/z 和 ROM 排布；
   炮定义省略 rom 时也可从配置的内嵌 Bit 模板自动推导，显式 rom 始终优先。

炮定义 JSON 结构（见 README 的示例）：
{
  "name": "Magnolia-640FTL",
  "aliases": ["magnolia"],
  "calculator": "Magnolia-640FTL.json",   // 同目录下的文件名，或直接内联对象
  "pearl_x": -18,
  "pearl_z": -6,
  "rom": {
    "layout": ["blue", "angle", "red"],
    "blue": [320, 1, 10, 640, 2, 20, 3, 4, 40, 80, 160],
    "red": [160, 80, 40, 4, 3, 20, 2, 640, 10, 1, 320],
    "angle": {"00": "West", "10": "East", "01": "South", "11": "North"}
  },
  "max_distance": 50,
  "max_ticks": 10000,
  "version": "Post1212"
}
"""

from __future__ import annotations

import json
import math
import os
from typing import Dict, List, Optional, Tuple

from .calc_core import Vec3

REQUIRED_CORNERS = ("NorthWestTNT", "NorthEastTNT", "SouthWestTNT", "SouthEastTNT")
VALID_LAYOUT_SECTIONS = ("blue", "angle", "red")
VALID_DIRECTIONS = ("North", "South", "East", "West")
WEAK_ROLES = ("standard", "multiplier", "direction")
_DIR_CN = {"北": "North", "南": "South", "东": "East", "西": "West"}
U32_MAX = 2 ** 32 - 1
_OFFSET_SCALE = 10 ** 12


def _is_u32(value) -> bool:
    """JSON 里的整数（bool 在 Python 里也是 int，要单独排除）。"""
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= U32_MAX


def _precise_sub(a: float, b: float) -> float:
    """按 Rust 端的定点 1e12 相减，和 PearlCalculatorRS 的 Offset 归一化对齐。"""
    scaled_a = a * _OFFSET_SCALE
    scaled_b = b * _OFFSET_SCALE
    # Rust f64::round 是四舍五入、半值远离 0；Python round 是银行家舍入。
    ia = math.floor(scaled_a + 0.5) if scaled_a >= 0 else math.ceil(scaled_a - 0.5)
    ib = math.floor(scaled_b + 0.5) if scaled_b >= 0 else math.ceil(scaled_b - 0.5)
    return (ia - ib) / _OFFSET_SCALE


def is_accumulation_config(cfg: dict) -> bool:
    """RS 的 Mode=Accumulation（界面名：堆叠模式/弱加载）。其他值沿用标准模式。"""
    if not isinstance(cfg, dict):
        return False
    return str(_pick(cfg, "Mode", "mode", default="Standard")).strip().lower() == "accumulation"


class CannonError(Exception):
    """配置有问题时抛出，消息直接给运维看。"""


def _pick(d: dict, *keys, default=None):
    """容忍 PascalCase / camelCase / snake_case 三种写法。

    计算器导出的配置是 PascalCase（"Pearl"），但分享码解出来、
    或者手抄的时候经常变成 camelCase，所以统一抹平。
    """
    for k in keys:
        if k in d:
            return d[k]
    norm = {str(k).replace("_", "").lower(): v for k, v in d.items()}
    for k in keys:
        v = norm.get(str(k).replace("_", "").lower())
        if v is not None:
            return v
    return default


def _vec(d: dict, what: str) -> Vec3:
    if not isinstance(d, dict):
        raise CannonError(f"{what} 不是坐标对象：{d!r}")
    x, y, z = _pick(d, "X", "x"), _pick(d, "Y", "y"), _pick(d, "Z", "z")
    if x is None or y is None or z is None:
        raise CannonError(f"{what} 缺少 X/Y/Z：{d!r}")
    return Vec3(float(x), float(y), float(z))


class RomLayout:
    """一门炮的 ROM 位排布。

    layout 决定三段的先后顺序（段内连续），这是唯一会因炮而异的东西。
    例：["blue","angle","red"] 表示先 11 位蓝、再 2 位角、再 11 位红。
    """

    def __init__(self, raw: dict):
        if not isinstance(raw, dict):
            raise CannonError("rom 必须是对象")

        layout = raw.get("layout") or ["blue", "angle", "red"]
        if not isinstance(layout, list) or not layout:
            raise CannonError("rom.layout 必须是非空数组")
        for name in layout:
            if name not in VALID_LAYOUT_SECTIONS:
                raise CannonError(f"rom.layout 里有未知段：{name}")
        if len(set(layout)) != len(layout):
            raise CannonError("rom.layout 有重复段")
        self.layout: List[str] = list(layout)

        self.blue_values = [int(v) for v in (raw.get("blue") or [])]
        self.red_values = [int(v) for v in (raw.get("red") or [])]
        if "blue" in layout and not self.blue_values:
            raise CannonError("rom.layout 含 blue，但没给 rom.blue 挡位列表")
        if "red" in layout and not self.red_values:
            raise CannonError("rom.layout 含 red，但没给 rom.red 挡位列表")

        angle_raw = raw.get("angle") or {}
        self.angle: Dict[str, str] = {}
        for bits, direction in angle_raw.items():
            bits = str(bits)
            if bits not in ("00", "01", "10", "11"):
                raise CannonError(f"rom.angle 的键必须是 00/01/10/11，收到 {bits!r}")
            direction = str(direction)
            # 允许写中文方向，统一成英文枚举
            direction = {"北": "North", "南": "South", "东": "East", "西": "West"}.get(
                direction, direction
            )
            if direction not in VALID_DIRECTIONS:
                raise CannonError(f"rom.angle[{bits}] 方向非法：{direction!r}")
            self.angle[bits] = direction
        if "angle" in layout and len(self.angle) != 4:
            raise CannonError("rom.layout 含 angle，rom.angle 必须给全 00/01/10/11 四种")

        # 显式 rom 为 False；从计算器配置内嵌的 Bit 模板推导时为 True
        self.derived_from_bit_template = False

    @classmethod
    def from_bit_template(cls, cfg: dict) -> Optional["RomLayout"]:
        """从 PearlCalculatorRS 配置内嵌的 Bit 模板推导有序对称 ROM。

        上游导出配置时：SideMode 是每侧槽位数；RedValues 是按界面顺序
        side_values.rev() 导出的挡位；DirectionMasks 是两位打角器位串到方向；
        IsRedArrowCenter 实际对应 is_swapped（红组是否在左侧）。
        每侧槽位关于打角器镜像对称，同一对称对的值相同。

        配置里完全没有模板字段时返回 None（普通计算器配置）；
        模板不完整或不合法时抛 CannonError，不猜。
        """
        if not isinstance(cfg, dict):
            return None
        side_mode = _pick(cfg, "SideMode")
        values_raw = _pick(cfg, "RedValues")
        masks_raw = _pick(cfg, "DirectionMasks")
        swapped_raw = _pick(cfg, "IsRedArrowCenter")

        # 有的导出文件会带空的模板默认值，这些都不算“配置了 ROM”
        if side_mode in (None, 0) and not values_raw and not masks_raw:
            return None

        missing = []
        if side_mode is None:
            missing.append("SideMode")
        if values_raw is None:
            missing.append("RedValues")
        if masks_raw is None:
            missing.append("DirectionMasks")
        if missing:
            raise CannonError("内嵌 Bit 模板不完整，缺少：" + "、".join(missing))

        if isinstance(side_mode, bool) or not isinstance(side_mode, int) or side_mode <= 0:
            raise CannonError(f"内嵌 Bit 模板的 SideMode 必须是正整数，收到 {side_mode!r}")
        if not isinstance(values_raw, list):
            raise CannonError("内嵌 Bit 模板的 RedValues 必须是数组")
        if len(values_raw) != side_mode:
            raise CannonError(
                f"内嵌 Bit 模板的 SideMode={side_mode}，但 RedValues 有 {len(values_raw)} 个挡位，两者必须一致"
            )
        values: List[int] = []
        for i, v in enumerate(values_raw):
            if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
                raise CannonError(f"内嵌 Bit 模板的 RedValues[{i}] 必须是正整数，收到 {v!r}")
            values.append(v)

        if not isinstance(masks_raw, dict):
            raise CannonError("内嵌 Bit 模板的 DirectionMasks 必须是对象")
        masks = {str(k): str(v) for k, v in masks_raw.items()}
        if set(masks) != {"00", "01", "10", "11"}:
            raise CannonError("内嵌 Bit 模板的 DirectionMasks 必须恰好给全 00/01/10/11 四种")
        cn_dirs = {"北": "North", "南": "South", "东": "East", "西": "West"}
        dirs = [cn_dirs.get(v, v) for v in masks.values()]
        if sorted(dirs) != sorted(VALID_DIRECTIONS):
            raise CannonError("内嵌 Bit 模板的 DirectionMasks 四个映射必须分别指向 North/South/East/West")

        # 旧导出可能没有这个字段，默认 false
        swapped = False if swapped_raw is None else swapped_raw
        if not isinstance(swapped, bool):
            raise CannonError(f"内嵌 Bit 模板的 IsRedArrowCenter 必须是 true/false，收到 {swapped_raw!r}")

        # 来源：pearl_calculator_ui 的 BitInputSection / BitResultSection 与
        # pearl_calculator_utils/config.rs 的 build_export_config。
        # 左→右 = topDisplay + 打角器两位 + botDisplay；
        # topDisplay = V，botDisplay = reversed(V)，导出的 RedValues = reversed(V)。
        original = list(values)
        if swapped:
            # 红组在左：红 = reversed(RedValues)=V，蓝 = RedValues=reversed(V)
            layout = ["red", "angle", "blue"]
            red_values = list(reversed(original))
            blue_values = original
        else:
            # 蓝组在左：蓝 = reversed(RedValues)=V，红 = RedValues=reversed(V)
            layout = ["blue", "angle", "red"]
            blue_values = list(reversed(original))
            red_values = original

        result = cls({
            "layout": layout,
            "blue": blue_values,
            "red": red_values,
            "angle": masks,
        })
        result.derived_from_bit_template = True
        return result

    @property
    def total_bits(self) -> int:
        n = 0
        if "blue" in self.layout:
            n += len(self.blue_values)
        if "angle" in self.layout:
            n += 2
        if "red" in self.layout:
            n += len(self.red_values)
        return n

    def angle_bits_for(self, direction: str) -> str:
        for bits, d in self.angle.items():
            if d == direction:
                return bits
        raise CannonError(f"rom.angle 里没有 {direction} 这个方向")

    def describe(self) -> str:
        parts = []
        for name in self.layout:
            if name == "blue":
                parts.append(f"蓝{len(self.blue_values)}位")
            elif name == "red":
                parts.append(f"红{len(self.red_values)}位")
            else:
                parts.append("角2位")
        return "+".join(parts) + f"={self.total_bits}位"


class WeakLoadRom:
    """弱加载炮的实物 ROM 描述：有序柱位 + 红蓝分层方向表。

    这是项目自有格式（不是 PearlCalculatorRS 的上游字段）。RS 的 RedValues/
    DirectionMasks 只描述计算器里的模板和两位打角器；实物弱加载炮每个柱位
    上下各一位，方向由红两位 + 蓝两位联合决定，且列顺序因炮而异。
    因此只按显式 weak_rom 标定建立这份模型，绝不从模板猜。
    """

    def __init__(self, raw: dict):
        if not isinstance(raw, dict):
            raise CannonError("weak_rom 必须是对象")

        upper = raw.get("upper", "red")
        lower = raw.get("lower", "blue")
        if upper not in ("red", "blue") or lower not in ("red", "blue"):
            raise CannonError("weak_rom 的 upper/lower 只能是 red 或 blue")
        if upper == lower:
            raise CannonError("weak_rom 的 upper 和 lower 必须分别是红、蓝两层")
        self.upper = upper
        self.lower = lower

        factor = raw.get("factor", 1)
        if not _is_u32(factor):
            raise CannonError(f"weak_rom.factor 必须是 1~{U32_MAX} 的整数，收到 {factor!r}")
        self.factor = factor

        columns_raw = raw.get("columns")
        if not isinstance(columns_raw, list) or not columns_raw:
            raise CannonError("weak_rom.columns 必须是非空数组（从第 1 柱起按实物顺序填写）")
        self.columns: List[dict] = []
        direction_count = 0
        std_weights = {"red": [], "blue": []}
        for i, col in enumerate(columns_raw):
            what = f"weak_rom.columns[{i}]"
            if not isinstance(col, dict):
                raise CannonError(f"{what} 必须是对象")
            role = col.get("role")
            if role not in WEAK_ROLES:
                raise CannonError(f"{what}.role 只能是 standard/multiplier/direction，收到 {role!r}")
            if role == "direction":
                direction_count += 1
                label = col.get("label")
                if label is None:
                    label = f"BIT{direction_count}"
                elif not isinstance(label, str) or not label.strip():
                    raise CannonError(f"{what}.label 必须是非空字符串")
                self.columns.append({
                    "role": role, "label": str(label).strip(), "number": i + 1,
                })
                continue

            item = {"role": role, "number": i + 1}
            for color, color_cn in (("red", "红"), ("blue", "蓝")):
                weight = col.get(color)
                if not _is_u32(weight):
                    raise CannonError(
                        f"{what}.{color} 必须是 1~{U32_MAX} 的正整数权重，收到 {weight!r}"
                    )
                if role == "multiplier" and weight * self.factor > U32_MAX:
                    raise CannonError(
                        f"{what}.{color}×factor={weight * self.factor} 超过无符号 32 位上限 {U32_MAX}"
                    )
                item[color] = weight
                if role == "standard":
                    std_weights[color].append(weight)
            self.columns.append(item)

        if direction_count < 1:
            raise CannonError("weak_rom.columns 至少要有一列 role=direction（每层一位）")
        if not any(c["role"] != "direction" for c in self.columns):
            raise CannonError("weak_rom.columns 里没有 standard/multiplier 的 TNT 权重列")
        # 标准挡位必须能从 0 连续补齐（上游 validate_bit_template 的同一条件）。
        # 倍率位只要求正整数，是否恰好补齐由实际编码检查；不同炮的倍率表可以不是纯二进制。
        for color, color_cn in (("red", "红"), ("blue", "蓝")):
            reach = 0
            for weight in sorted(std_weights[color]):
                if weight > reach + 1:
                    raise CannonError(
                        f"weak_rom 的{color_cn}层标准位有缺口：当前最多连续到 {reach}，下一档却是 {weight}"
                    )
                reach += weight

        directions_raw = raw.get("directions")
        if not isinstance(directions_raw, dict):
            raise CannonError("weak_rom.directions 必须是 North/South/East/West 到红蓝位元的对象")
        parsed_dirs: Dict[str, dict] = {}
        name_map = {**{k.lower(): v for k, v in _DIR_CN.items()}, **{k.lower(): k for k in VALID_DIRECTIONS}}
        name_map.update({v.lower(): v for v in VALID_DIRECTIONS})
        for raw_name, row in directions_raw.items():
            name = _DIR_CN.get(raw_name, raw_name)
            if isinstance(name, str):
                name = name_map.get(name.strip().lower(), name)
            if name not in VALID_DIRECTIONS:
                raise CannonError(f"weak_rom.directions 含未知方向：{raw_name!r}")
            if name in parsed_dirs:
                raise CannonError(f"weak_rom.directions 重复给出方向 {name}")
            what = f"weak_rom.directions[{raw_name}]"
            if not isinstance(row, dict):
                raise CannonError(f"{what} 必须是含 red/blue 位元组的对象")
            item = {}
            for color, color_cn in (("red", "红"), ("blue", "蓝")):
                bits = row.get(color)
                if not isinstance(bits, list) or len(bits) != direction_count:
                    raise CannonError(
                        f"{what}.{color} 必须是长度 {direction_count} 的数组（每个方向列一位）"
                    )
                for j, bit in enumerate(bits):
                    if isinstance(bit, bool) or not isinstance(bit, int) or bit not in (0, 1):
                        raise CannonError(f"{what}.{color}[{j}] 只能是整数 0 或 1，收到 {bit!r}")
                item[color] = tuple(bits)
            parsed_dirs[name] = item
        if set(parsed_dirs) != set(VALID_DIRECTIONS):
            missing = [d for d in VALID_DIRECTIONS if d not in parsed_dirs]
            raise CannonError("weak_rom.directions 必须给全 North/South/East/West，缺少：" + "、".join(missing))
        seen: Dict[Tuple[int, ...], str] = {}
        for d in VALID_DIRECTIONS:
            key = parsed_dirs[d]["red"] + parsed_dirs[d]["blue"]
            if key in seen:
                raise CannonError(f"weak_rom.directions 的 {seen[key]} 和 {d} 四位编码完全相同，无法区分方向")
            seen[key] = d
        self.directions = {d: parsed_dirs[d] for d in VALID_DIRECTIONS}

        max_tnt = raw.get("max_tnt")
        if max_tnt is not None and (isinstance(max_tnt, bool) or not isinstance(max_tnt, int) or max_tnt < 0):
            raise CannonError(f"weak_rom.max_tnt 必须是非负整数，收到 {max_tnt!r}")
        self.max_tnt = max_tnt
        self.provenance = "显式 weak_rom"
        self.is_weak = True
        self.derived_from_bit_template = False

    def count_role(self, role: str) -> int:
        return sum(1 for c in self.columns if c["role"] == role)

    @property
    def column_count(self) -> int:
        return len(self.columns)

    @property
    def total_bits(self) -> int:
        # 每根柱有上下两层，每层各一位。
        return len(self.columns) * 2

    def weights_for(self, color: str, role: str) -> List[int]:
        return [c[color] for c in self.columns if c["role"] == role]

    def max_tnt_for(self, color: str) -> int:
        """该颜色理论可贡献的最大 TNT（所有标准位和倍率位都选上）。"""
        total = 0
        for c in self.columns:
            if c["role"] == "standard":
                total += c[color]
            elif c["role"] == "multiplier":
                total += c[color] * self.factor
        return total

    def describe(self) -> str:
        layer = {"red": "红", "blue": "蓝"}
        return "弱加载 上{}下{} 标准{}+方向{}+倍率{}={}柱({}位)".format(
            layer[self.upper], layer[self.lower],
            self.count_role("standard"), self.count_role("direction"),
            self.count_role("multiplier"), self.column_count, self.total_bits,
        )


class Cannon:
    """一门炮的运行时数据：计算器配置 + 珍珠坐标 + ROM 排布。"""

    def __init__(self, source_file: str, data: dict, defaults: Optional[dict] = None):
        self.source_file = source_file
        self.name = str(data.get("name") or os.path.splitext(os.path.basename(source_file))[0])
        self.aliases = [str(a) for a in (data.get("aliases") or [])]
        self.enabled = bool(data.get("enabled", True))

        cfg = data.get("calculator")
        if isinstance(cfg, str):
            path = os.path.join(os.path.dirname(source_file), cfg)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
            except FileNotFoundError:
                raise CannonError(f"找不到计算器配置：{path}")
            except json.JSONDecodeError as e:
                raise CannonError(f"计算器配置不是合法 JSON：{path} ({e})")
        if not isinstance(cfg, dict):
            raise CannonError("缺少 calculator（文件名或内联对象）")
        self.config = cfg
        self.mode = "Accumulation" if is_accumulation_config(cfg) else "Standard"

        pearl = _pick(cfg, "Pearl", "pearl")
        if not isinstance(pearl, dict):
            raise CannonError("计算器配置缺少 Pearl")
        pos = _pick(pearl, "Position", "position")
        motion = _pick(pearl, "Motion", "motion")
        if not isinstance(pos, dict) or not isinstance(motion, dict):
            raise CannonError("计算器配置的 Pearl 缺少 Position/Motion")

        self.config_pearl = _vec(pos, "Pearl.Position")
        self.pearl_motion = _vec(motion, "Pearl.Motion")

        # 珍珠的 x/z 由运维给，计算器配置里那对通常是 0,0（相对坐标）
        self.pearl_x = float(data.get("pearl_x", self.config_pearl.x))
        self.pearl_z = float(data.get("pearl_z", self.config_pearl.z))

        # 上游 normalize_config 会先用 Offset.X/Z 平移四角 TNT 的 x/z（不动 y 和珍珠）。
        # 例如 360 的原始四角是 0.49/-0.76，偏移 -0.135 后才是实物相对炮口的 ±0.625。
        offset_raw = _pick(cfg, "Offset", "offset") or {}
        if not isinstance(offset_raw, dict):
            raise CannonError("计算器配置的 Offset 必须是含 X/Z 的对象")
        try:
            offset_x = float(_pick(offset_raw, "X", "x", default=0.0))
            offset_z = float(_pick(offset_raw, "Z", "z", default=0.0))
        except (TypeError, ValueError):
            raise CannonError(f"计算器配置的 Offset.X/Z 必须是数字，收到 {offset_raw!r}")
        if not (math.isfinite(offset_x) and math.isfinite(offset_z)):
            raise CannonError(f"计算器配置的 Offset.X/Z 必须是有限数字，收到 {offset_raw!r}")
        self.offset_x = offset_x
        self.offset_z = offset_z

        self.corners: Dict[str, Vec3] = {}
        for key in REQUIRED_CORNERS:
            raw = _pick(cfg, key, key.replace("TNT", ""))
            if raw is None:
                raise CannonError(f"计算器配置缺少 {key}")
            corner = _vec(raw, key)
            self.corners[key.replace("TNT", "")] = Vec3(
                _precise_sub(corner.x, offset_x), corner.y, _precise_sub(corner.z, offset_z),
            )

        self.default_red_direction = _pick(
            cfg, "DefaultRedTNTDirection", "defaultRedTNTDirection", "DefaultRedDirection",
            default="NorthWest",
        )
        self.default_blue_direction = _pick(
            cfg, "DefaultBlueTNTDirection", "defaultBlueTNTDirection", "DefaultBlueDirection",
            default="NorthEast",
        )
        for what, d in (("默认红组方向", self.default_red_direction),
                        ("默认蓝组方向", self.default_blue_direction)):
            if d not in ("NorthWest", "NorthEast", "SouthWest", "SouthEast"):
                raise CannonError(f"{what} 非法：{d!r}")

        vert = _pick(cfg, "VerticalTNT", "verticalTNT")
        if vert:
            vertical = _vec(vert, "VerticalTNT")
            self.vertical_tnt = Vec3(
                _precise_sub(vertical.x, offset_x), vertical.y, _precise_sub(vertical.z, offset_z),
            )
        else:
            self.vertical_tnt = None

        if self.is_accumulation:
            # 弱加载沿袭上游：MaxTNT 仅作配置展示/标定参考，不参与候选截断。
            raw_max = data.get("max_tnt", _pick(cfg, "MaxTNT", "maxTNT", default=0))
            self.max_tnt = int(raw_max or 0)
        else:
            self.max_tnt = int(data.get("max_tnt", _pick(cfg, "MaxTNT", "maxTNT", default=1280) or 1280))
        self.max_vertical_tnt = data.get("max_vertical_tnt")

        defaults = defaults or {}
        self.max_distance = float(data.get("max_distance", defaults.get("max_distance", 50.0)))
        self.max_ticks = int(data.get("max_ticks", defaults.get("max_ticks", 10000)))
        self.version = str(data.get("version", defaults.get("version", "Post1212")))
        if self.version not in ("Legacy", "Post1205", "Post1212"):
            raise CannonError(f"version 只能是 Legacy/Post1205/Post1212，收到 {self.version!r}")

        # ROM 选择顺序（刻意不把 RS 的两位模板当成弱加载实物 ROM）：
        #   显式 weak_rom → 显式旧式 rom（兼容）→ 无标定，仅计算。
        # 插件不内置任何具体炮的实物标定；强加载炮的显式 rom / 内嵌模板推导保持原行为。
        explicit_rom = data.get("rom")
        explicit_weak = data.get("weak_rom")
        if explicit_weak is not None and explicit_rom is not None:
            raise CannonError("weak_rom 和旧式 rom 不能同时填写；弱加载实物布局只用 weak_rom")
        self.rom_missing_reason = None
        if self.is_accumulation:
            if explicit_weak is not None:
                self.rom = WeakLoadRom(explicit_weak)
            elif explicit_rom:
                # 保留老用户显式旧式 2 位布局的兼容；不拿它冒充弱加载实物 ROM。
                self.rom = RomLayout(explicit_rom)
            else:
                self.rom = None
                self.rom_missing_reason = (
                    "这门弱加载炮没有配置实物 ROM 标定（weak_rom）。计算器配置里的 Bit/倍率模板"
                    "不是实物柱序，插件不会据此猜测；仍可 !!pc calc 解算 TNT。要生成 ROM，请在炮定义里"
                    "用 weak_rom 写明有序柱位、分层方向和倍率（可参考 examples/360FTL-ELEVATE.cannon.json）。"
                )
        else:
            if explicit_weak is not None:
                raise CannonError("weak_rom 只适用于 Mode=Accumulation 的弱加载炮")
            if explicit_rom:
                self.rom = RomLayout(explicit_rom)
            else:
                rom = RomLayout.from_bit_template(cfg)
                if rom is None:
                    raise CannonError(
                        "炮定义省略了 rom，而计算器配置没有可用的内嵌 Bit 模板"
                        "（SideMode/RedValues/DirectionMasks）；请补全 rom，或使用带 Bit 模板的导出配置"
                    )
                self.rom = rom
        self.note = str(data.get("note") or "")

    @property
    def is_accumulation(self) -> bool:
        return self.mode == "Accumulation"

    # --- calc_core 需要的接口 ---
    @property
    def pearl_position(self) -> Vec3:
        # 计算器内部把珍珠放在 (0, y, 0)，水平位移都相对炮口，
        # 目标点再减去 pearl_x/z 换算到同一坐标系。
        return Vec3(0.0, self.config_pearl.y, 0.0)

    def corner(self, name: str) -> Vec3:
        return self.corners[name]

    def matches(self, token: str) -> bool:
        t = token.strip().lower()
        return t == self.name.lower() or t in (a.lower() for a in self.aliases)


def load_cannons(directory: str, defaults: Optional[dict] = None) -> tuple[Dict[str, Cannon], List[str]]:
    """扫描目录，返回 (炮表, 错误列表)。单个文件坏掉不影响其它炮加载。

    支持三种放置方式：
    - 带 "calculator" 的炮定义；
    - 把带内嵌 Bit 模板的纯计算器配置直接当炮（炮名取文件名去扩展名）；
    - 炮定义和它引用的纯计算器配置同目录混放（被引用的配置不重复当炮）。
    """
    cannons: Dict[str, Cannon] = {}
    errors: List[str] = []
    if not os.path.isdir(directory):
        return cannons, [f"目录不存在：{directory}"]

    entries = []
    for fname in sorted(os.listdir(directory)):
        if not fname.lower().endswith(".json"):
            continue
        path = os.path.join(directory, fname)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            errors.append(f"{fname}: JSON 语法错误 ({e})")
        except Exception as e:
            errors.append(f"{fname}: {type(e).__name__}: {e}")
        else:
            if isinstance(data, dict):
                entries.append((fname, path, data))

    # 第一遍：找出所有炮定义引用的计算器配置，避免同一门炮被加载两次。
    referenced = set()
    for fname, path, data in entries:
        target = data.get("calculator")
        if isinstance(target, str):
            referenced.add(os.path.normcase(os.path.abspath(
                os.path.join(os.path.dirname(path), target))))

    # 第二遍：按文件名顺序加载。
    for fname, path, data in entries:
        try:
            if "calculator" in data:
                cannon = Cannon(path, data, defaults)
            else:
                if os.path.normcase(os.path.abspath(path)) in referenced:
                    # 炮定义引用的纯计算器配置，跟随炮定义加载即可
                    continue
                if not is_accumulation_config(data):
                    if RomLayout.from_bit_template(data) is None:
                        errors.append(
                            f"{fname}: 未加载——这是计算器配置，但没有可取用的内嵌 Bit 模板。请添加含 "
                            f"calculator 与 rom 的炮定义，或导出带 SideMode/RedValues/DirectionMasks 的配置"
                        )
                        continue
                # 纯计算器配置直接作为炮：名字取文件名去扩展名。
                # 弱加载（Mode=Accumulation）即使没有 Bit/倍率模板也加载，至少可以算弹道；
                # 标准配置仍要求内嵌 Bit 模板，才能自动推导旧式 ROM。
                cannon = Cannon(path, {"calculator": fname}, defaults)
            if not cannon.enabled:
                continue
            cannons[cannon.name] = cannon
        except CannonError as e:
            errors.append(f"{fname}: {e}")
        except Exception as e:  # 兜底，避免一个坏文件让整个插件加载失败
            errors.append(f"{fname}: {type(e).__name__}: {e}")
    return cannons, errors

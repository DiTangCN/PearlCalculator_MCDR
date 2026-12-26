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
import os
from typing import Dict, List, Optional

from .calc_core import Vec3

REQUIRED_CORNERS = ("NorthWestTNT", "NorthEastTNT", "SouthWestTNT", "SouthEastTNT")
VALID_LAYOUT_SECTIONS = ("blue", "angle", "red")
VALID_DIRECTIONS = ("North", "South", "East", "West")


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

        self.corners: Dict[str, Vec3] = {}
        for key in REQUIRED_CORNERS:
            raw = _pick(cfg, key, key.replace("TNT", ""))
            if raw is None:
                raise CannonError(f"计算器配置缺少 {key}")
            self.corners[key.replace("TNT", "")] = _vec(raw, key)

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
        self.vertical_tnt = _vec(vert, "VerticalTNT") if vert else None

        self.max_tnt = int(data.get("max_tnt", _pick(cfg, "MaxTNT", "maxTNT", default=1280) or 1280))
        self.max_vertical_tnt = data.get("max_vertical_tnt")

        defaults = defaults or {}
        self.max_distance = float(data.get("max_distance", defaults.get("max_distance", 50.0)))
        self.max_ticks = int(data.get("max_ticks", defaults.get("max_ticks", 10000)))
        self.version = str(data.get("version", defaults.get("version", "Post1212")))
        if self.version not in ("Legacy", "Post1205", "Post1212"):
            raise CannonError(f"version 只能是 Legacy/Post1205/Post1212，收到 {self.version!r}")

        # 显式 rom 永远优先（有些炮的物理排布和配置里的模板并不一样）
        explicit_rom = data.get("rom")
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
                if RomLayout.from_bit_template(data) is None:
                    errors.append(
                        f"{fname}: 未加载——这是计算器配置，但没有可取用的内嵌 Bit 模板。请添加含 "
                        f"calculator 与 rom 的炮定义，或导出带 SideMode/RedValues/DirectionMasks 的配置"
                    )
                    continue
                # 纯计算器配置直接作为炮：名字取文件名去扩展名，rom 从内嵌模板推导
                cannon = Cannon(path, {"calculator": fname}, defaults)
            if not cannon.enabled:
                continue
            cannons[cannon.name] = cannon
        except CannonError as e:
            errors.append(f"{fname}: {e}")
        except Exception as e:  # 兜底，避免一个坏文件让整个插件加载失败
            errors.append(f"{fname}: {type(e).__name__}: {e}")
    return cannons, errors

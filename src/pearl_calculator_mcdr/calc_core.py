"""珍珠炮弹道计算核心。

移植自 addre98/PearlCalculatorRS 的 pearl_calculator_core（MIT License），
原项目：https://github.com/addre98/PearlCalculatorRS

为什么自己移植而不用 WASM：服务器跑在 Linux，MCDR 是纯 Python 环境。
原 WASM 是 wasm-bindgen 产物，重度依赖 JS 侧的 serde 对象传递，
没有 Node 就起不来；而给 MC 服务器装 Node/wasmtime 是额外的运维负担。
移植后单文件纯 Python，无任何第三方依赖。

与原实现的差异（都是有意的）：
1. 位置按 tick 用闭式解直接算，不逐 tick 累加。
   原因是原版为了"只检查少数几个 tick"仍要从 0 模拟到该 tick，
   10000 tick 的搜索在 Python 里会跑到十几秒；闭式解把单次候选验证降到 O(命中 tick 数)。
2. Legacy 版本（<=1.20.4）原版用 f32 累加，这里统一用 f64 近似。
   实测环境是 MC 26.1.2，走 Post1212 分支；Legacy 只作为兼容保留。
3. 没有世界碰撞体（原版传空切片），省掉了 AABB 相关代码。
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# 物理常数（与 Minecraft 原版一致）
# ---------------------------------------------------------------------------
GRAVITY = 0.03            # 珍珠每 tick 受到的重力加速度
DRAG = 0.99               # 珍珠每 tick 的速度衰减
TNT_EXPLOSION_RADIUS = 8.0
TNT_ENTITY_Y_OFFSET = 0.06125   # 0.98 * 0.0625
PEARL_HEIGHT = 0.25
PEARL_EXPLOSION_Y_FACTOR = 0.85
EPS = 1e-10

# 版本枚举用字符串表示，和计算器 JSON / 网页版保持一致
VERSION_LEGACY = "Legacy"
VERSION_POST_1205 = "Post1205"
VERSION_POST_1212 = "Post1212"

# 默认搜索参数，与网页版写死的值一致
DEFAULT_MAX_TICKS = 10000
DEFAULT_MAX_DISTANCE = 50.0
SEARCH_RADIUS = 5


class Vec3:
    """三维向量。用 __slots__ 是因为候选验证会创建几十万个实例。"""

    __slots__ = ("x", "y", "z")

    def __init__(self, x: float = 0.0, y: float = 0.0, z: float = 0.0):
        self.x = float(x)
        self.y = float(y)
        self.z = float(z)

    # --- 基本运算 ---
    def __add__(self, o: "Vec3") -> "Vec3":
        return Vec3(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o: "Vec3") -> "Vec3":
        return Vec3(self.x - o.x, self.y - o.y, self.z - o.z)

    def __mul__(self, k: float) -> "Vec3":
        return Vec3(self.x * k, self.y * k, self.z * k)

    __rmul__ = __mul__

    def __truediv__(self, k: float) -> "Vec3":
        return Vec3(self.x / k, self.y / k, self.z / k)

    def dot(self, o: "Vec3") -> float:
        return self.x * o.x + self.y * o.y + self.z * o.z

    def cross(self, o: "Vec3") -> "Vec3":
        return Vec3(
            self.y * o.z - self.z * o.y,
            self.z * o.x - self.x * o.z,
            self.x * o.y - self.y * o.x,
        )

    def length(self) -> float:
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

    def length_sq(self) -> float:
        return self.x * self.x + self.y * self.y + self.z * self.z

    def distance_sq(self, o: "Vec3") -> float:
        return (self.x - o.x) ** 2 + (self.y - o.y) ** 2 + (self.z - o.z) ** 2

    def distance_2d_sq(self, o: "Vec3") -> float:
        return (self.x - o.x) ** 2 + (self.z - o.z) ** 2

    def __repr__(self) -> str:  # 便于日志排查
        return f"Vec3({self.x:.6f}, {self.y:.6f}, {self.z:.6f})"


# ---------------------------------------------------------------------------
# 方向（位标志，和原版一致：N=1, S=2, E=4, W=8）
# ---------------------------------------------------------------------------
DIR_BITS = {"North": 1, "South": 2, "East": 4, "West": 8}
DIR_INVERT = {"North": "South", "South": "North", "East": "West", "West": "East"}

LAYOUT_TO_CARDINAL = {
    "NorthWest": ("North", "West"),
    "NorthEast": ("North", "East"),
    "SouthWest": ("South", "West"),
    "SouthEast": ("South", "East"),
}
CARDINAL_TO_LAYOUT = {
    frozenset(("North", "West")): "NorthWest",
    frozenset(("North", "East")): "NorthEast",
    frozenset(("South", "West")): "SouthWest",
    frozenset(("South", "East")): "SouthEast",
}


def layout_bits(layout: str) -> int:
    a, b = LAYOUT_TO_CARDINAL[layout]
    return DIR_BITS[a] | DIR_BITS[b]


def bits_to_layout(bits: int) -> str:
    names = [n for n, b in DIR_BITS.items() if bits & b]
    key = frozenset(names[:2])
    # 原版是 if/elif 链，落到最后就是 SouthEast，这里保持一致
    return CARDINAL_TO_LAYOUT.get(key, "SouthEast")


def direction_from_angle(angle: float) -> str:
    """与 Rust 的 Direction::from_angle 完全一致（左闭右开区间）。"""
    if -135.0 <= angle < -45.0:
        return "East"
    if -45.0 <= angle < 45.0:
        return "South"
    if 45.0 <= angle < 135.0:
        return "West"
    return "North"


def directions_from_angle_with_fallbacks(angle: float) -> List[str]:
    """角度落在 45° 边界附近时，两个方向都试一遍。

    这是原版的行为：斜着打的时候红蓝组的判定会翻转，只算一个方向可能漏解。
    """
    near = lambda b: abs(angle - b) < 10.0
    if near(-45.0):
        return ["South", "East"]
    if near(45.0):
        return ["West", "South"]
    if near(135.0):
        return ["North", "West"]
    if near(-135.0):
        return ["East", "North"]
    return [direction_from_angle(angle)]


# ---------------------------------------------------------------------------
# TNT 爆炸对珍珠的冲量
# ---------------------------------------------------------------------------
def tnt_motion(pearl_pos: Vec3, tnt_pos: Vec3) -> Vec3:
    """单颗 TNT 在 tnt_pos 爆炸时给 pearl_pos 处珍珠的速度增量。

    对应 MC 的爆炸公式（曝光度按 1 处理，原版同样如此）：
    方向 = 珍珠中心到爆炸中心的单位向量，强度 = 1 - 距离/8。
    """
    adjusted = Vec3(tnt_pos.x, tnt_pos.y + TNT_ENTITY_Y_OFFSET, tnt_pos.z)
    delta = pearl_pos - adjusted
    dist = delta.length()
    if dist >= TNT_EXPLOSION_RADIUS:
        return Vec3()

    # y 方向不是直接用珍珠坐标，而是取珍珠中心偏下的位置（0.85 倍高度），
    # 这是原版模拟爆炸中心到实体中心的偏移。
    ev = Vec3(
        delta.x,
        pearl_pos.y + PEARL_EXPLOSION_Y_FACTOR * PEARL_HEIGHT - adjusted.y,
        delta.z,
    )
    elen = ev.length()
    if abs(elen) < EPS:
        return Vec3()
    return ev / elen * (1.0 - dist / TNT_EXPLOSION_RADIUS)


# ---------------------------------------------------------------------------
# 弹道：闭式解
# ---------------------------------------------------------------------------
class Trajectory:
    """给定初始位置/速度的珍珠轨迹，pos_at(t) 直接返回第 t tick 的位置。

    Post1212（>=1.21.2）的执行顺序是 重力 -> 阻力 -> 位移：
        v_t = (v_{t-1} + g) * d
        p_t = p_{t-1} + v_t
    展开后 p_t 是等比数列求和，可以直接算，不用循环。
    """

    __slots__ = ("origin", "motion", "version", "_d_pow_cache")

    def __init__(self, origin: Vec3, motion: Vec3, version: str = VERSION_POST_1212):
        self.origin = origin
        self.motion = motion
        self.version = version
        # 缓存 d^t，tick 很多时反复 pow 是纯浪费
        self._d_pow_cache: Dict[int, float] = {}

    def _d_pow(self, t: int) -> float:
        v = self._d_pow_cache.get(t)
        if v is None:
            v = math.pow(DRAG, t)
            if len(self._d_pow_cache) < 200000:
                self._d_pow_cache[t] = v
        return v

    def pos_at(self, t: int) -> Vec3:
        if t <= 0:
            return Vec3(self.origin.x, self.origin.y, self.origin.z)
        return Vec3(
            self.origin.x + self._horiz(self.motion.x, t),
            self.origin.y + self._vert(self.motion.y, t),
            self.origin.z + self._horiz(self.motion.z, t),
        )

    # 水平方向不受重力影响
    def _horiz(self, v0: float, t: int) -> float:
        if self.version == VERSION_POST_1212:
            return v0 * DRAG * (1.0 - self._d_pow(t)) / (1.0 - DRAG)
        return v0 * (1.0 - self._d_pow(t)) / (1.0 - DRAG)

    def _vert(self, v0: float, t: int) -> float:
        g = -GRAVITY
        geo = (1.0 - self._d_pow(t)) / (1.0 - DRAG)   # sum_{k=0..t-1} d^k
        if self.version == VERSION_POST_1212:
            # v_k = v0*d^k + g*d*(d^k-1)/(d-1)，p_t = sum_{k=1..t} v_k
            grav_term = g * DRAG / (DRAG - 1.0) * (DRAG * geo - t)
            return v0 * DRAG * geo + grav_term
        # Post1205/Legacy：先位移后更新，p_t = sum_{k=0..t-1} v_k
        grav_term = g / (DRAG - 1.0) * (geo - t)
        return v0 * geo + grav_term


# ---------------------------------------------------------------------------
# 理论解：对每个 tick 反解出需要多少红/蓝 TNT
# ---------------------------------------------------------------------------
def _round_half_away(x: float) -> int:
    """Rust 的 f64::round 是"四舍五入、远离零"，Python 的 round 是银行家舍入。"""
    return int(math.floor(x + 0.5)) if x >= 0 else int(math.ceil(x - 0.5))


def solve_theoretical_tnt(
    red_vec: Vec3,
    blue_vec: Vec3,
    vert_vec: Vec3,
    start_pos: Vec3,
    start_motion: Vec3,
    destination: Vec3,
    max_ticks: int,
    version: str,
    plane_intercept_y: bool,
) -> Dict[Tuple[int, int, int], List[int]]:
    """逐 tick 反解 (red, blue, vert) 的"理论值"，返回 {组合: [可用 tick]}。

    这里的推导就是原版的核心：位移对初速是线性的，
    所以把目标位移按 t tick 的累计系数除回去，就能得到需要的初速，
    再线性组合红/蓝冲量向量得到 TNT 数量。
    """
    true_distance = destination - start_pos
    groups: Dict[Tuple[int, int, int], List[int]] = {}

    denominator = red_vec.z * blue_vec.x - blue_vec.z * red_vec.x
    is_3d = vert_vec.length_sq() > EPS
    if not is_3d and abs(denominator) < EPS:
        return groups

    g = -GRAVITY
    sim_grav_vel = 0.0
    sim_grav_pos = 0.0
    sim_motion_vel = Vec3(start_motion.x, start_motion.y, start_motion.z)
    sim_motion_pos = Vec3()
    previous_divider = 0.0
    previous_grav_pos = 0.0
    previous_motion_pos = Vec3()

    for tick in range(1, max_ticks + 1):
        previous_grav_pos = sim_grav_pos
        previous_motion_pos = Vec3(sim_motion_pos.x, sim_motion_pos.y, sim_motion_pos.z)

        # 纯重力项（不含初速）
        if version == VERSION_POST_1212:
            sim_grav_vel = (sim_grav_vel + g) * DRAG
        else:
            sim_grav_vel = sim_grav_vel * DRAG + g
        sim_grav_pos += sim_grav_vel

        # 初速项
        if version == VERSION_POST_1212:
            nx, dx = sim_motion_vel.x * DRAG, sim_motion_vel.x * DRAG
            ny, dy = sim_motion_vel.y * DRAG, sim_motion_vel.y * DRAG
            nz, dz = sim_motion_vel.z * DRAG, sim_motion_vel.z * DRAG
        else:
            nx, dx = sim_motion_vel.x * DRAG, sim_motion_vel.x
            ny, dy = sim_motion_vel.y * DRAG, sim_motion_vel.y
            nz, dz = sim_motion_vel.z * DRAG, sim_motion_vel.z
        sim_motion_vel = Vec3(nx, ny, nz)
        sim_motion_pos = sim_motion_pos + Vec3(dx, dy, dz)

        compensated = Vec3(
            true_distance.x - sim_motion_pos.x,
            true_distance.y - (sim_grav_pos + sim_motion_pos.y),
            true_distance.z - sim_motion_pos.z,
        )

        numerator = 1.0 - math.pow(DRAG, tick)
        proj = DRAG if version == VERSION_POST_1212 else 1.0
        divider = proj * numerator / (1.0 - DRAG)

        if is_3d:
            target = compensated / divider
            solved = _solve_3d(red_vec, blue_vec, vert_vec, target)
            if solved is not None:
                _push(groups, tick, *solved)
        elif plane_intercept_y:
            prev_base = Vec3(
                previous_motion_pos.x,
                previous_grav_pos + previous_motion_pos.y,
                previous_motion_pos.z,
            )
            cur_base = Vec3(
                sim_motion_pos.x,
                sim_grav_pos + sim_motion_pos.y,
                sim_motion_pos.z,
            )
            solved = _solve_plane(
                red_vec, blue_vec, true_distance, prev_base, cur_base,
                previous_divider, divider, denominator,
            )
            if solved is not None:
                _push(groups, tick, solved[0], solved[1], 0.0)
        else:
            true_red = (compensated.z * blue_vec.x - compensated.x * blue_vec.z) / denominator
            true_blue = (compensated.x - true_red * red_vec.x) / blue_vec.x
            _push(groups, tick, true_red / divider, true_blue / divider, 0.0)

        previous_divider = divider

    return groups


def _push(groups, tick: int, red: float, blue: float, vertical: float) -> None:
    r = _round_half_away(red)
    b = _round_half_away(blue)
    v = _round_half_away(vertical)
    if r >= 0 and b >= 0 and v >= 0:
        groups.setdefault((r, b, v), []).append(tick)


def _solve_3d(red: Vec3, blue: Vec3, vert: Vec3, target: Vec3) -> Optional[Tuple[float, float, float]]:
    det = red.dot(blue.cross(vert))
    if abs(det) < EPS:
        return None
    dr = target.dot(blue.cross(vert))
    db = red.dot(target.cross(vert))
    dv = red.dot(blue.cross(target))
    return dr / det, db / det, dv / det


def _solve_plane(
    red_vec: Vec3,
    blue_vec: Vec3,
    true_distance: Vec3,
    prev_base: Vec3,
    cur_base: Vec3,
    prev_divider: float,
    cur_divider: float,
    denominator: float,
) -> Optional[Tuple[float, float]]:
    """y 截面拦截时，落点不是一个 tick 的位置，而是穿过 y=dest.y 的那一点。

    所以要在"上一 tick 基点 -> 当前 tick 基点"这条线段上找交点，
    再按插值系数把 divider 也插值，最后解出红蓝数量。
    """
    y_from_x = (red_vec.z * blue_vec.y - blue_vec.z * red_vec.y) / denominator
    y_from_z = (blue_vec.x * red_vec.y - red_vec.x * blue_vec.y) / denominator

    base_delta = cur_base - prev_base
    numerator = (
        true_distance.y
        - prev_base.y
        - y_from_x * (true_distance.x - prev_base.x)
        - y_from_z * (true_distance.z - prev_base.z)
    )
    denom_s = base_delta.y - y_from_x * base_delta.x - y_from_z * base_delta.z

    if abs(denom_s) <= EPS:
        if abs(numerator) <= EPS:
            t = 0.5
        else:
            return None
    else:
        t = numerator / denom_s

    if t < -EPS or t > 1.0 + EPS:
        return None
    t = min(1.0, max(0.0, t))

    base_at = prev_base + base_delta * t
    divider_at = prev_divider + (cur_divider - prev_divider) * t
    if abs(divider_at) <= EPS:
        return None

    mx = (true_distance.x - base_at.x) / divider_at
    mz = (true_distance.z - base_at.z) / divider_at
    r = (mz * blue_vec.x - mx * blue_vec.z) / denominator
    b = (mx * red_vec.z - mz * red_vec.x) / denominator
    return r, b


# ---------------------------------------------------------------------------
# 候选扩展：理论值附近 ±5 逐个验证
# ---------------------------------------------------------------------------
def generate_candidates(
    groups: Dict[Tuple[int, int, int], List[int]],
    max_tnt: int,
    max_vertical_tnt: Optional[int],
    has_vertical: bool,
    is_3d: bool,
) -> Dict[Tuple[int, int, int], List[int]]:
    """把每个理论组合周围 ±5 的红/蓝数量都试一遍。

    为什么要搜：理论值是实数解，实际 TNT 只能整数、且红蓝挡位有限，
    四舍五入到整数后落点会有偏差，附近几个整数里往往有更准的。
    """
    v_range = (-1, 0, 1) if (has_vertical and is_3d) else (0,)
    out: Dict[Tuple[int, int, int], List[int]] = {}

    for (cr, cb, cv), ticks in groups.items():
        for dr in range(-SEARCH_RADIUS, SEARCH_RADIUS + 1):
            for db in range(-SEARCH_RADIUS, SEARCH_RADIUS + 1):
                for dv in v_range:
                    r = cr + dr
                    b = cb + db
                    v = cv + dv
                    if r < 0 or b < 0 or v < 0:
                        continue
                    if max_tnt > 0 and not has_vertical and max(r, b) > max_tnt:
                        continue
                    if max_vertical_tnt is not None and v > max_vertical_tnt:
                        continue
                    out.setdefault((r, b, v), []).extend(ticks)
    return out


# ---------------------------------------------------------------------------
# 验证：按候选的红蓝数量真跑一遍弹道
# ---------------------------------------------------------------------------
def _scan_hits(
    origin: Vec3,
    motion: Vec3,
    destination: Vec3,
    ticks: Sequence[int],
    version: str,
    check_3d: bool,
    plane_intercept_y: bool,
    max_distance_sq: float,
    min_descent: float = 0.0,
) -> Optional[Tuple[float, int, Vec3, Vec3]]:
    """返回 (距离, tick, 命中点, 该 tick 的速度)；没有合格命中则 None。"""
    traj = Trajectory(origin, motion, version)
    best = None
    for t in ticks:
        prev = traj.pos_at(t - 1)
        cur = traj.pos_at(t)

        if plane_intercept_y:
            point = _plane_intersection(prev, cur, destination.y)
            if point is None:
                continue
            d2 = point.distance_2d_sq(destination)
        else:
            # 地面模式没有 y 截面，只能看"经过时离目标多近"。
            # 必须要求珍珠已经落到炮口以下，否则会冒出"飞起来两 tick 就精准掠过"
            # 这种数值上成立、实际根本打不出来的解（蓝 500 那种）。
            if cur.y > origin.y - min_descent:
                continue
            point = cur
            d2 = cur.distance_sq(destination) if check_3d else cur.distance_2d_sq(destination)

        if d2 > max_distance_sq:
            continue
        if best is None or d2 < best[0] or (d2 == best[0] and t < best[1]):
            best = (d2, t, point)
    if best is None:
        return None
    d2, t, point = best
    return math.sqrt(d2), t, point, traj.pos_at(t)


def _plane_intersection(a: Vec3, b: Vec3, target_y: float) -> Optional[Vec3]:
    """线段 a->b 与水平面 y=target_y 的交点（只处理真正穿过的情况）。"""
    da = a.y - target_y
    if abs(da) <= EPS:
        return Vec3(a.x, a.y, a.z)
    db = b.y - target_y
    if abs(db) <= EPS:
        return Vec3(b.x, b.y, b.z)
    dy = b.y - a.y
    if abs(dy) <= EPS or (da > 0) == (db > 0):
        return None
    t = (target_y - a.y) / dy
    return Vec3(a.x + (b.x - a.x) * t, a.y + dy * t, a.z + (b.z - a.z) * t)


class TNTResult:
    """一条解算结果，对应计算器结果表里的一行。"""

    __slots__ = (
        "distance", "tick", "red", "blue", "vertical", "total",
        "direction", "yaw", "pitch", "end_pos", "end_motion",
    )

    def __init__(self, distance, tick, red, blue, vertical, direction, yaw, pitch, end_pos, end_motion):
        self.distance = distance
        self.tick = tick
        self.red = red
        self.blue = blue
        self.vertical = vertical
        self.total = red + blue + vertical
        self.direction = direction
        self.yaw = yaw
        self.pitch = pitch
        self.end_pos = end_pos
        self.end_motion = end_motion

    def __repr__(self) -> str:
        return (
            f"<TNTResult {self.direction} R{self.red} B{self.blue} "
            f"d={self.distance:.2f} t={self.tick}>"
        )


def validate_candidates(
    candidates: Dict[Tuple[int, int, int], List[int]],
    red_vec: Vec3,
    blue_vec: Vec3,
    vert_vec: Vec3,
    pearl_position: Vec3,
    pearl_motion: Vec3,
    destination: Vec3,
    max_distance_sq: float,
    plane_intercept_y: bool,
    version: str,
    flight_direction: str,
    min_descent: float = 0.0,
) -> List[TNTResult]:
    check_3d = plane_intercept_y or vert_vec.length_sq() > EPS
    best: Dict[Tuple[int, int, int], TNTResult] = {}

    for (r, b, v), ticks in candidates.items():
        uniq = sorted(set(ticks))
        if not uniq or uniq[-1] == 0:
            continue

        motion = pearl_motion + red_vec * r + blue_vec * b + vert_vec * v
        hit = _scan_hits(
            pearl_position, motion, destination, uniq, version,
            check_3d, plane_intercept_y, max_distance_sq, min_descent,
        )
        if hit is None:
            continue

        dist, tick, point, end_motion = hit
        flight = point - pearl_position
        h_dist = math.sqrt(flight.x ** 2 + flight.z ** 2)
        yaw = math.degrees(math.atan2(-flight.x, flight.z))
        pitch = math.degrees(math.atan2(-flight.y, h_dist)) if h_dist > 0 else (
            90.0 if flight.y < 0 else -90.0
        )

        res = TNTResult(dist, tick, r, b, v, flight_direction, yaw, pitch, point, end_motion)
        cur = best.get((r, b, v))
        if cur is None:
            best[(r, b, v)] = res
        elif abs(res.distance - cur.distance) < EPS:
            if res.tick < cur.tick:
                best[(r, b, v)] = res
        elif res.distance < cur.distance:
            best[(r, b, v)] = res

    return sorted(best.values(), key=lambda x: x.distance)


# ---------------------------------------------------------------------------
# 红蓝向量：把方向 + 炮的四个角 TNT 位置换算成冲量向量
# ---------------------------------------------------------------------------
def resolve_vectors(cannon, direction: str) -> Tuple[Vec3, Vec3, Vec3]:
    """返回 (red_vec, blue_vec, vert_vec)。

    红蓝两组的 TNT 位置是"跟着飞行方向变"的：默认红/蓝各占一个角，
    另外两个角由飞行方向 + 反方向拼出来。这是原版 vector 解析的等价实现。
    """
    pearl_pos = cannon.pearl_position
    blue_duper = cannon.default_blue_direction or "NorthEast"
    red_duper = cannon.default_red_direction or "NorthWest"

    blue_bits = layout_bits(blue_duper)
    dir_bit = DIR_BITS[direction]

    if (dir_bit & blue_bits) == 0:
        blue_loc = cannon.corner(blue_duper)
        other = (~(dir_bit | blue_bits)) & 0b1111
        red_loc = cannon.corner(bits_to_layout(other | DIR_BITS[DIR_INVERT[direction]]))
    else:
        red_loc = cannon.corner(red_duper)
        red_bits = layout_bits(red_duper)
        other = (~(dir_bit | red_bits)) & 0b1111
        blue_loc = cannon.corner(bits_to_layout(other | DIR_BITS[DIR_INVERT[direction]]))

    red_vec = tnt_motion(pearl_pos, red_loc)
    blue_vec = tnt_motion(pearl_pos, blue_loc)
    vert_vec = tnt_motion(pearl_pos, cannon.vertical_tnt) if cannon.vertical_tnt else Vec3()
    return red_vec, blue_vec, vert_vec


# ---------------------------------------------------------------------------
# 顶层入口
# ---------------------------------------------------------------------------
def calculate_tnt_amount(
    cannon,
    destination_x: float,
    destination_z: float,
    destination_y: Optional[float] = None,
    max_tnt: Optional[int] = None,
    max_ticks: int = DEFAULT_MAX_TICKS,
    max_distance: float = DEFAULT_MAX_DISTANCE,
    version: str = VERSION_POST_1212,
    plane_intercept_y: Optional[bool] = None,
    min_descent: float = 5.0,
) -> List[TNTResult]:
    """解算：给定炮和目标坐标，返回按偏差升序排列的所有可行方案。

    destination_y 给定时默认走 y 截面拦截（和网页版勾选"y 截面"等价）。
    """
    pearl_pos = cannon.pearl_position
    dest = Vec3(destination_x - cannon.pearl_x, destination_y or 0.0, destination_z - cannon.pearl_z)
    true_distance = dest - pearl_pos
    if true_distance.length_sq() < EPS:
        return []

    if plane_intercept_y is None:
        plane_intercept_y = destination_y is not None

    yaw = math.degrees(math.atan2(-(dest.x - pearl_pos.x), dest.z - pearl_pos.z))
    directions = directions_from_angle_with_fallbacks(yaw)

    max_d2 = max_distance * max_distance
    if max_tnt is None:
        # 上游 Accumulation 不按 MaxTNT 截断候选；0 在 generate_candidates 中表示不设上限。
        # 仍保留显式传入 max_tnt 的调用方语义，也不放宽竖组自己的限制。
        max_tnt = 0 if getattr(cannon, "is_accumulation", False) else cannon.max_tnt
    results: List[TNTResult] = []

    for direction in directions:
        red_vec, blue_vec, vert_vec = resolve_vectors(cannon, direction)
        groups = solve_theoretical_tnt(
            red_vec, blue_vec, vert_vec, pearl_pos, cannon.pearl_motion,
            dest, max_ticks, version, plane_intercept_y,
        )
        is_3d = vert_vec.length_sq() > EPS
        candidates = generate_candidates(
            groups, max_tnt, cannon.max_vertical_tnt,
            cannon.vertical_tnt is not None, is_3d,
        )
        results.extend(validate_candidates(
            candidates, red_vec, blue_vec, vert_vec, pearl_pos, cannon.pearl_motion,
            dest, max_d2, plane_intercept_y, version, direction, min_descent,
        ))

    results.sort(key=lambda r: r.distance)
    return results

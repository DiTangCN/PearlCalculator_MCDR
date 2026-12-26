# PearlCalculator_MCDR 技术手册

> 面向：要改代码、排查算错、加功能的人。只讲**当前实现**，不是需求文档。
> 对应版本：1.3.3。代码量约 3.4k 行（插件约 2.25k + 测试约 1.1k），全部读完约 1 小时。

目录：[1 背景](#1-背景与术语) · [2 架构](#2-总体架构) · [3 物理模型](#3-物理模型精度与边界) ·
[4 求解算法](#4-求解算法) · [5 ROM 编码](#5-rom-编码) · [6 配置系统](#6-配置系统) ·
[7 MCDR 集成层](#7-mcdr-集成层) · [8 差异与限制](#8-与上游网页版的差异及已知限制) ·
[9 测试与发布](#9-测试与发布) · [10 扩展指南](#10-扩展指南) · [11 排错速查](#11-排错速查)

---

## 1. 背景与术语

珍珠炮（FTL pearl cannon）用大量 TNT 的爆炸冲量把末影珍珠加速到极高速度，把它打到一个
预设目标。一门炮能打到哪、打多准，取决于红组/蓝组各用了多少颗 TNT、以及方向位选哪个方向。
游戏内没法直接看出"该摆多少"，所以需要算。

本手册按当前实现涉及的三类炮组织术语：**强加载炮（强炮）**、**弱加载炮（弱炮）**、
**三维矢量炮**。前两类支持弹道解算；强加载炮输出旧的段式 ROM，弱加载炮只有在炮定义显式写出
`weak_rom` 时才输出实物柱位 ROM。三维矢量炮暂不支持，详见第 8 节。

| 术语 | 含义 |
| --- | --- |
| 珍珠炮 / 炮 | 一台机器。本插件里对应一份计算器配置 + 一份炮定义 |
| 红组 / 蓝组 | 两组 TNT 阵列。各自的总冲量向量方向不同，数量相加得到初速 |
| 强加载炮（强炮，`Standard`） | RS 配置里 `Mode=Standard` 的一类炮（旧稿旧称，本手册统一改称强加载炮/强炮）。用红蓝两组 TNT 加两位方向位；ROM 是旧的 `RomLayout` 分段位串，可由显式 `rom` 或强加载炮配置内嵌的 Bit 模板推导 |
| 弱加载炮（弱炮，`Accumulation`） | RS 配置里 `"Mode":"Accumulation"` 的一类炮，也称蓄力炮。弱加载区块里的实体暂不运算，用大量 TNT 复制加速并释放累计冲量；本插件的解算仍按上游一次叠加的自由飞行模型，不模拟逐 tick 弱加载物理。只有显式 `weak_rom` 才给出实物 ROM |
| 三维矢量炮 | 由多个方向/速度矢量的炮组合打击空中目标的第三类炮。本插件暂不支持：不能解算，也不能生成其 ROM；源码里保留的竖组求解分支不等于支持，见第 8 节 |
| 方向位 / 方向选通（旧称"打角器"） | 决定炮朝向的位/机构，四个基本朝向。本手册按语境改称"方向位/方向选通"；仅强加载旧布局的 `rom.angle`、RS `DirectionMasks` 模板和旧渲染仍保留"打角器"原名与两位选通语义。弱加载方向不能由它推 |
| 方向位（弱加载） | 实物上红、蓝两层各自有若干方向位列（360 为每色 2 位、共 4 位），四方向按整张红+蓝位表查，不能由 RS `DirectionMasks` 或强加载旧 `rom.angle` 替代 |
| 倍率位 / 蓄力次数 | 弱加载炮先用来扣大数的档位。每档激活一次贡献 `权重 × factor`，例如 360 示例的 256 档贡献 `256×1360=348160`，不是选 256 次 |
| 标准位 | 弱加载炮扣掉倍率贡献后，用较小权重凑余数的 TNT 挡位；只是降序贪心补偿，不保证任意总数都能精确表示 |
| 上下层 / 柱位 | 弱加载实物每根柱的上下各有一个位，360 等成品炮为上红下蓝，本插件用 `upper/lower` 显式声明；一根柱可能属于标准、方向或倍率段 |
| ROM | 炮上一串开关（0/1）。这里不再只指 TNT 模板：强加载炮是分段位串，每位对应一个 TNT 挡位或旧式两位方向线；弱加载炮是**实物柱位/层序位串**，每位对应某柱某层（360 示例共 23 柱、每柱上下各一位=46 位）。**顺序因炮而异** |
| 挡位 | 一个开关控制的 TNT 数，例如 320、160、20、1…… |
| y 截面 / y 截面拦截 | 只要求珍珠在某高度 `y` 时水平位置接近目标，不要求落点 |
| 地面落点 | 不给 `y`：珍珠下降到炮口以下后，水平方向最接近目标的那一刻 |
| tick | MC 的 1/20 秒。弹道计算的最小时间单位 |

本插件解决的是**会话式的一发解算**：在聊天栏里说"用哪门炮打哪"，拿到若干可行方案，
挑一个，拿到该炮的 ROM 位串。不做常驻面板、不做多人的权限体系、不连外部服务。

---

## 2. 总体架构

```
                 MCDR 进程（Python 3.11）
┌────────────────────────────────────────────────────────────┐
│ pearl_calculator_mcdr/__init__.py   运行时层                │
│   on_load / on_unload   加载配置、注册指令、注册帮助          │
│   cmd_calc / cmd_pick / cmd_rom / cmd_list / cmd_info      │
│   _sessions             每个玩家一份最近解算结果             │
│   RText 渲染            列表、[选择] 按钮、悬停挡位表          │
│                    │                  ▲                    │
│                    ▼                  │                    │
│ cannon_data.py    配置层            rom.py  编码层          │
│   load_cannons()    扫描+校验       build() 分派编码         │
│   Cannon          运行时对象        decompose() 强加载炮 DP  │
│   RomLayout       强加载炮排布      _build_weak() 弱加载两阶段│
│   WeakLoadRom     弱加载实物标定    WeakRomResult 分层柱序   │
│                    │                              │        │
│                    ▼                              │        │
│ calc_core.py      计算层（纯 Python，不 import MCDR）        │
│   Vec3 / 方向位运算 / tnt_motion() / Trajectory（闭式解）     │
│   solve_theoretical_tnt()  逐 tick 反解理论值                │
│   generate_candidates()    理论值 ±5 扩展                    │
│   validate_candidates()    真跑弹道、取最小偏差、排序          │
│   calculate_tnt_amount()   顶层入口                          │
└────────────────────────────────────────────────────────────┘
      ▲                                         ▲
      │ 读文件                                   │ 输出
 config/pearl_calculator_mcdr/               聊天栏（RText）
   config.json    插件配置                     · 方案列表
   cannons/                                    · ROM 位串（可点击复制）
     XXX.json            计算器导出的配置（强加载炮可带内嵌 Bit 模板；弱加载炮至少可计算）
     XXX.cannon.json     可选的炮定义（强加载炮用旧 rom；弱加载炮只用 weak_rom 显式标定）
```

### 模块职责

| 文件 | 行数 | 职责 | 依赖 MCDR？ |
| --- | --- | --- | --- |
| `calc_core.py` | ~679 | 弹道物理、求解、验证；弱加载仅影响默认 `max_tnt` 上限传递 | 否 |
| `cannon_data.py` | ~648 | 读配置/Offset/Mode、校验、构造 `Cannon` / `RomLayout` / `WeakLoadRom`；强加载炮的旧 `rom`/内嵌模板推导，弱加载炮只从显式 `weak_rom` 建实物模型（插件代码不内置具体炮标定；`examples/` 只是显式示例） | 否 |
| `rom.py` | ~260 | 强加载炮 DP 拆解与旧位串；弱加载两阶段稳定贪心、物理柱报告 `WeakRomResult` | 否 |
| `__init__.py` | ~660 | MCDR 生命周期、指令、会话、强加载/弱加载两套渲染、欢迎帮助页 | 是 |

依赖方向单向：`__init__ → {cannon_data, rom, calc_core}`，`cannon_data → calc_core.Vec3`，
`rom → cannon_data.CannonError、WeakLoadRom`，`cannon_data → calc_core`。`calc_core` 不反向依赖任何模块（除标准库 `math`、`typing`），
所以可以单独拿去做批处理或对拍（`tests/try_calc.py` 就是例子）。

### 一次 `!!pc calc` 的数据流

```
玩家聊天 "!!pc calc magnolia 1000 128 -1000"
  → 命令树 Literal('!!pc') → Literal('calc') → Text('cannon') → GreedyText('coords')
  → cmd_calc()                       （新线程）
      → _find_cannon('magnolia')     别名/名字匹配，取到 Cannon
      → _parse_coords("1000 128 -1000")   3 个数 = y 截面；2 个数 = 地面
      → calculate_tnt_amount(cannon, x, z, y)
          → 目标相对化：dest = (x - pearl_x, y or 0, z - pearl_z)
          → yaw → directions_from_angle_with_fallbacks(yaw)  通常 1 个方向，±45/±135 附近 2 个
          → 对每个方向：
              resolve_vectors(cannon, direction) → red_vec, blue_vec, vert_vec
              solve_theoretical_tnt(...)        → { (r,b,v): [tick...] }
              generate_candidates(...)          → { (r,b,v): [tick...] }   (±5)
              validate_candidates(...)          → [TNTResult]               (按 distance 排序)
          → 合并所有方向，再按 distance 排序
      → 存 Session（最近一次结果）
      → _render_results()  最多列 max_results_shown 条，带 [选择] 按钮
  → 玩家点 [选择] → "!!pc pick 1"
  → cmd_pick() → 先查 cannon.rom；为 None 直接回生成 ROM 失败 → rom.build(cannon.rom, red, blue, direction) → _render_rom()
      → 强加载炮旧 RomLayout：DP 生成 RomResult（旧流程未改）
      → 弱加载炮 WeakLoadRom（只来自显式 weak_rom）：两阶段贪心生成 WeakRomResult → _render_weak_rom() 按物理柱序显示
      → 弱加载炮 rom=None（未写 weak_rom）：pick/rom 回复缺失原因与 weak_rom 指引；calc 不受影响
```

---

## 3. 物理模型（精度与边界）

`calc_core.py` 是 [PearlCalculatorRS](https://github.com/addre98/PearlCalculatorRS) 的
`pearl_calculator_core` 的**逐函数移植**，不是重新推导。所以改物理前请先看上游，别凭直觉改。

### 3.1 常数

| 名称 | 值 | 来源 |
| --- | --- | --- |
| `GRAVITY` | 0.03 | 珍珠每 tick 向下的速度增量 |
| `DRAG` | 0.99 | 每 tick 速度乘以 0.99 |
| `TNT_EXPLOSION_RADIUS` | 8.0 | 爆炸影响半径 |
| `TNT_ENTITY_Y_OFFSET` | 0.06125 | TNT 实体中心修正（0.98 × 1/16） |
| `PEARL_HEIGHT` | 0.25 | 珍珠碰撞箱高 |
| `PEARL_EXPLOSION_Y_FACTOR` | 0.85 | 计算爆炸方向时取的珍珠高度比例 |
| `EPS` | 1e-10 | 浮点判零阈值 |

### 3.2 三个物理版本

MC 在不同版本改过实体移动的执行顺序，`version` 字段选择其一：

| 版本 | 适用 | 每 tick 顺序（速度 v、位置 p） |
| --- | --- | --- |
| `Legacy` | ≤ 1.20.4 | 先位移 `p += v`，再 `v = v × 0.99 − 0.03`（f32） |
| `Post1205` | 1.20.5 ~ 1.21.1 | 先位移，再 `v = v × 0.99 − 0.03`（f64） |
| `Post1212` | ≥ 1.21.2 | `v = (v − 0.03) × 0.99`，再位移 `p += v` |

注意 `Post1212` 中"先更新速度、后位移"，所以第 1 tick 移动的是**更新后的**速度，
而前两个版本第 1 tick 移动的是初始速度。`v` 是三维向量，重力只作用于 y 分量。

既有记录里的实测环境（MC 26.1.2）走 `Post1212`；1.3.1 做了本地回归与只读离线 WASM 对照，1.3.2、1.3.3 更新了方向规则及显示回归；这些都是本地/离线验证，不是游戏内实测。`Legacy` 只做了 f64 近似（原版是 f32 累加），
不保证逐位一致，属于保留的兼容路径。

### 3.3 闭式解（为什么快）

`Trajectory.pos_at(t)` 直接给出第 t tick 后的位置，不逐 tick 累加。记 `d = 0.99`、
`g = −0.03`、`geo(t) = (1 − d^t)/(1 − d)`：

- **Post1212**
  - 水平：`p_t = v0 · d · geo(t)`
  - 垂直：`p_t = v0 · d · geo(t) + g · d/(d−1) · (d · geo(t) − t)`
- **Post1205 / Legacy**
  - 水平：`p_t = v0 · geo(t)`
  - 垂直：`p_t = v0 · geo(t) + g/(d−1) · (geo(t) − t)`

推导：Post1212 的 `v_k = (v_{k−1} + g)·d` 展开是等比数列加常数项，`p_t = Σ v_k` 是两次求和，
都能写成闭式。我验证过：与上游 WASM 的 `calculate_raw_trace` 在第 1、2、3、100、126、127
tick 的位置逐位对比，差异只在 1e-5 量级（浮点累加顺序不同），见第 9 节。

`solve_theoretical_tnt` 里仍然逐 tick 循环（`max_ticks` 最多 10000，代价可以忽略），
但候选验证 `validate_candidates` 用它一次性取任意 tick 的位置，把"每个候选模拟到第 t tick"
的成本从 O(t) 降到 O(1)。

### 3.4 TNT 爆炸冲量

`tnt_motion(pearl_pos, tnt_pos)` 返回单颗 TNT 对珍珠的速度增量：

```
tnt' = tnt + (0, 0.06125, 0)
delta = pearl − tnt'
dist  = |delta|                      # 三维距离，用于强度和范围判定
if dist ≥ 8: 增量 = 0
方向向量 = normalize( delta.x,
                      pearl.y + 0.85 × 0.25 − tnt'.y,   # y 用修正后的中心
                      delta.z )
增量 = 方向向量 × (1 − dist / 8)
```

两个细节容易看错：
- **强度**用未修正的 `delta` 长度；**方向**的 y 分量换成 `pearl.y + 0.85×珍珠高 − tnt'.y`。
  这是上游对 MC 爆炸中心偏移的近似，照抄不要"顺手改对"。
- `dist ≥ 8` 返回零向量，不会因为除以零炸掉。

### 3.5 红蓝向量：四角与方向

炮的四个角（`NorthWestTNT` 等）是**相对炮口/珍珠的局部坐标**，每门炮不同。
给定飞行方向，红组和蓝组各用哪两个角，由 `DefaultRedTNTDirection` / `DefaultBlueTNTDirection`
和方向位运算决定（`resolve_vectors`）：

```
方向位：North=1, South=2, East=4, West=8
布局→位：NorthWest=N|W, NorthEast=N|E, SouthWest=S|W, SouthEast=S|E

blue_bits = 蓝组默认布局的位或
if (方向位 & blue_bits) == 0:
    蓝角 = 蓝组默认布局
    红角 = 布局( ((~(方向位 | blue_bits)) & 0b1111) | 反方向位 )
else:
    红角 = 红组默认布局
    蓝角 = 布局( ((~(方向位 | red_bits)) & 0b1111) | 反方向位 )
```

以 Magnolia 为例（蓝默认 `SouthWest`，红默认 `NorthEast`）：朝 East（方向位 4）时 `4 & 10 = 0`，
蓝仍用 `SouthWest`，红落到 `((~14)&15)|8 = 1|8 = 9`，即 `NorthWest`；朝 North（方向位 1）时蓝仍用 `SouthWest`，
红落到 `SouthEast`。**结果里同一组红/蓝出现 `East`、`North` 两条且坐标相同**，就是因为这两个方向
最终选出的红/蓝角组合碰巧给出相同冲量；方位名按 1.3.3 起统一使用的英文全称书写。

### 3.6 方向判定

`yaw = degrees(atan2(−(dest.x − pearl.x), dest.z − pearl.z))`，然后：

| 角度区间（度） | 方向 |
| --- | --- |
| `[−135, −45)` | East |
| `[−45, 45)` | South |
| `[45, 135)` | West |
| 其余 | North |

**边界回退**：`yaw` 距 `±45` 或 `±135` 小于 10° 时，`directions_from_angle_with_fallbacks`
返回两个候选方向（`−45→[South, East]`、`45→[West, South]`、`135→[North, West]`、
`−135→[East, North]`），两个方向都会算。原因是斜 45° 附近红蓝判定会随微小偏差翻转，
只试一个方向会漏解。这是上游行为，别删。

---

## 4. 求解算法

### 4.1 输入归一化

- 炮内部坐标系：珍珠在 `(0, pearl_y, 0)`，`pearl_y` 取计算器配置的 `Pearl.Position.Y`（世界高度）。
- 目标点：`dest = (target_x − pearl_x, target_y or 0, target_z − pearl_z)`。
  `pearl_x/pearl_z` 是炮定义里运维填的世界坐标；计算器配置里的 `Pearl.Position.X/Z` 通常是 0。
- `true_distance = dest − pearl.position`。

### 4.2 理论反解（逐 tick）

对 `tick = 1..max_ticks`，把"只受重力"和"初速贡献"分开累加：

```
gravity_only:  v_g = (v_g + g)·d        (Post1212；其它版本 v_g = v_g·d + g)
               p_g += v_g
initial_motion: v_m' = v_m·d, disp = v_m'   (Post1212；其它版本 disp = v_m)
               p_m += disp
compensated = true_distance − (p_m.x, p_g + p_m.y, p_m.z)
divider     = proj · (1 − d^tick)/(1 − d)      # proj = d (Post1212) 或 1
```

`compensated` 是"扣除当前 tick 的重力和初始速度后，还需要多少位移"；`divider` 是单位初速在
t tick 内产生的位移系数。两者相除就是需要的"有效初速"，再分解到红/蓝/竖三个冲量向量上。

**y 截面模式**（`plane_intercept_y`）不直接用 tick 末位置，而是要求轨迹在某两个相邻 tick
之间穿过水平面 `y = dest.y`。`_solve_plane` 做线性插值求穿过时刻 `τ`：

```
base(t) = (p_m.x, p_g + p_m.y, p_m.z)        # 与初速无关的"基准轨迹"
y_from_x = (red.z·blue.y − blue.z·red.y) / D
y_from_z = (blue.x·red.y − red.x·blue.y) / D
D = red.z·blue.x − blue.z·red.x

numerator   = dest.y − base_prev.y − y_from_x·(dest.x − base_prev.x) − y_from_z·(dest.z − base_prev.z)
denominator = Δbase.y − y_from_x·Δbase.x − y_from_z·Δbase.z
τ = numerator / denominator        # 必须在 [−EPS, 1+EPS]，再钳到 [0,1]
```

然后用插值后的 `base(τ)` 和 `divider(τ)` 解二元一次方程得到红、蓝的实数解
（`_solve_plane` 最后几行）。

**地面模式**（不给 y）走 else 分支：用 `compensated` 直接在水平面上解红蓝，除以 `divider`。

**三维模式**：`vert_vec` 非零时用 `_solve_3d`（解 3×3 线性方程组，Cramer）。这条分支移植了，
但端到端没有启用——见第 8 节。

所有结果用"四舍五入、远离零"取整（`_round_half_away`；Python 内置 `round` 是银行家舍入，
会和上游差 1）。只保留 r、b、v 都 ≥ 0 的解，记入 `groups[(r,b,v)].append(tick)`。

### 4.3 候选扩展

理论值是实数；实际 TNT 只能整数，挡位也是离散的。所以对每个理论 `(r,b,v)`，
枚举 r∈[r−5, r+5]、b∈[b−5, b+5]（`SEARCH_RADIUS = 5`）；有竖组时 v 再 ±1。
过滤：

- 任一为负 → 丢
- `max_tnt > 0` 且非竖组炮且 `max(r,b) > max_tnt` → 丢
- `max_vertical_tnt` 有值时 `v > max_vertical_tnt` → 丢

同一个 `(r,b,v)` 的多个 tick 会合并成一个列表——**这就是为什么 `validate_candidates`
拿到的是"一个组合 + 一串 tick"**。

**强加载炮与弱加载炮的上限来源（1.3.1 起）**：`generate_candidates` 的过滤条件本身没变，仍只在
`max_tnt > 0` 时执行第二条。变化在 `calculate_tnt_amount` 解析默认上限的那一行：

```python
if max_tnt is None:
    max_tnt = 0 if getattr(cannon, 'is_accumulation', False) else cannon.max_tnt
```

因此 `Accumulation` 默认传 `0`，不再按 `MaxTNT`/`cannon.max_tnt` 截断（即使 RS 配置的 `MaxTNT` 是正数，
或炮定义给它写了更小的 `max_tnt`）；强加载炮（`Standard`）默认仍传 `cannon.max_tnt`。若调用方显式传入
`max_tnt=...`，两种模式都按该显式值过滤；竖组仍始终单独受 `max_vertical_tnt` 限制。
`MaxTNT` 在弱加载里只作参考和显示，不用于容量推导，也不代表物理复制次数限制。
这对应上游 `generate_candidates` 唯一的模式特判，其余反解、±5 扩展和闭式验证完全复用，
**没有逐 tick 的弱加载/实体不运算/复制累计模型**。

### 4.4 候选验证

对每个 `(r,b,v)`：

```
motion0 = pearl_motion + r·red_vec + b·blue_vec + v·vert_vec
对每个 tick ∈ 去重后的列表：
    prev = pos_at(t−1), cur = pos_at(t)          # 闭式解，O(1)
    y 截面：
        point = 线段 prev→cur 与 y = dest.y 的交点（真正穿过才算）
        d²    = 交点到 (dest.x, dest.z) 的水平距离²
    地面：
        若 cur.y > origin.y − min_descent(5) → 跳过   # 还没落到炮口以下
        d²    = 2D 或 3D 距离²（有竖向量时 3D）
    若 d² > max_distance² → 跳过
    取 d² 最小；并列取 tick 更小的
```

得到最佳命中后，算 `yaw/pitch`（`flight = 命中点 − 珍珠原点`，`yaw = atan2(−flight.x, flight.z)`，
`pitch = atan2(−flight.y, 水平距离)`，水平距离为 0 时退化为 ±90°），构造 `TNTResult`。
同一 `(r,b,v)` 在**单个方向内**只保留最好的一条（距离差 < EPS 时比 tick），最后按距离排序。

> `min_descent=5` 是插件在移植之外**唯一的行为改动**。原因：地面模式没有地形信息，
> 不加限制会把"飞起来两 tick 就正好掠过目标"这种数值上成立、实战打不出来的解排在最前面
> （实测会出现蓝 497 之类的答案）。改成"必须已经下降到炮口下方 5 格"后，剩下的是
> 正常下降段掠过的解。它由 `calculate_tnt_amount(..., min_descent=...)` 控制，默认 5.0。

### 4.5 结果整理

- 每个飞行方向分别求一遍，最终结果合并后按 `distance` 升序排序。
- `TNTResult` 字段：`distance, tick, red, blue, vertical, total, direction, yaw, pitch,
  end_pos, end_motion`。`end_pos` 在炮内部坐标系，渲染时再加 `pearl_x/pearl_z` 得到世界坐标。
- 同一 `(r,b)` 在不同方向下是两条独立结果（方向不同 → 旧式 ROM 的方向位不同），都要保留。

### 4.6 复杂度与实测

- 理论反解：O(max_ticks)，与实际结果数无关。
- 候选数：`121 × 理论组合数`（×(1 或 3)，有竖组时）。理论组合数受"round 后非负"限制，
  通常只有几百个 tick 能产生非负解。
- 每个候选的验证：只遍历它的有效 tick，每个 tick O(1) 闭式解。
- 实测（Python 3.13，本机）：

| 目标 | 模式 | 结果数 | 耗时 |
| --- | --- | --- | --- |
| Magnolia (1000, 128, −1000) | y 截面 | 4 | ~30 ms |
| Magnolia (3000, 128, −3000) | y 截面 | 2 | ~33 ms |
| Magnolia (5000, 128, 5000) | y 截面 | 2 | ~31 ms |
| Magnolia (100, 128, 100) | y 截面 | 4 | ~30 ms |
| Magnolia (1000, −1000) | 地面 | 112 | ~1.9 s |

1.3.0 开发期弱加载探针（本机 Python 3.15，完整配置加载后走公开 `calculate_tnt_amount`，约 20 ms）。这是当时的开发机测量，1.3.1、1.3.2 与 1.3.3 未重新计时；回归只断言前两行的方案结果（360 East 蓝 2 红 29、Lavandula East 蓝 28 红 18）、各 1 条方案，以及纯配置未写 `weak_rom` 时解算不受影响。下表方向按现行规范写英文全称，便于与现在输出对照：

| 目标 | 模式 | 结果 | 耗时 |
| --- | --- | --- | --- |
| 360 (1000, 128, −1000) | y 截面 / Accumulation | 1 条：East，蓝 2 红 29，偏差 30.19 格，t=583 | ~0.02 s |
| Lavandula (1000, 128, −1000) | y 截面 / Accumulation | 1 条：East，蓝 28 红 18，偏差 39.83 格，t=476 | ~0.02 s |
| 360 (2000, 200, −2000) | y 截面 / Accumulation | 1 条：East，蓝 2 红 45 | ~0.02 s |
| Lavandula (2000, 200, −2000) | y 截面 / Accumulation | 1 条：East，蓝 28 红 33 | ~0.02 s |

绕过 `MaxTNT` 会扩大候选集，但这两组真实配置的 y 截面目标仍在几十毫秒量级；地面模式
可能更慢，沿用同一护栏 `max_ticks`、`max_distance` 与最终结果数配置。性能数据是开发机探针，
不等同于服务器/游戏实测。

地面模式慢是因为珍珠一直下坠，水平方向会在目标附近停留很多 tick，每个候选的有效 tick
列表很长；这是物理决定的，不是实现问题。

---

## 5. ROM 编码

### 5.1 数据模型

`RomLayout` 是旧的两位方向分段布局：由炮定义的显式 `rom` 字段构造，或强加载炮省略 `rom` 时由 `from_bit_template()` 推导：

| 属性 | 说明 |
| --- | --- |
| `layout` | 段顺序，例如 `["blue","angle","red"]`，段内连续，每段只能出现一次 |
| `blue_values` / `red_values` | 按**物理 ROM 顺序**排列的挡位值 |
| `angle` | `{"00": "West", "10": "East", ...}`，必须 4 组全给（如果 layout 含 angle） |
| `derived_from_bit_template` | 显式 `rom` 为 False；从计算器配置的内嵌 Bit 模板推导时为 True |

`total_bits` = 各段长度之和（angle 固定 2 位）。`describe()` 输出人类可读的
`蓝11位+角2位+红11位=24位`，`!!pc info` 和列表里用。
`derived_from_bit_template=True` 时，`!!pc info` 额外显示「ROM 来源  计算器配置内嵌 Bit 模板（自动推导）」；这里的“自动推导”只指强加载炮旧布局，与弱加载实物标定无关。

弱加载炮（`Mode=Accumulation`）的实物 ROM 使用独立的 `WeakLoadRom` / `WeakRomResult` 与两阶段解码；它**只由炮定义里显式写出的 `weak_rom` 构造**，字段、校验和渲染见 **5.6**。旧 `RomLayout` 只服务强加载炮，以及弱加载炮显式旧 `rom` 的兼容用法；它不代表弱加载实物柱序。

### 5.2 从内嵌 Bit 模板推导（仅强加载炮 Standard 的有序对称 ROM）

> `Mode=Accumulation` 从不走这条推导：其 `RedValues`/`MultiplierValues` 只描述上游计算模板，
> 不能直接当弱加载实物 ROM。弱加载另见 5.6；强加载炮的旧模板行为保持 1.2.0 原样。

新版 PearlCalculatorRS 的强加载炮计算器配置（导出配置 / 分享码）可能内嵌一套 Bit 模板：
`SideMode`（每侧槽位数）、`RedValues`（按界面顺序导出的挡位数组）、
`DirectionMasks`（两位方向选通位串 → 方向；强加载旧模板字段，保留其原义，旧渲染里称“打角器”）和可选的 `IsRedArrowCenter`。
它对应**红蓝两组各自有序、槽位关于中央方向位（旧称打角器）镜像对称（同一对称对挡位值相同）**的 ROM。

`RomLayout.from_bit_template(cfg)` 的读取与校验：

1. 完全没有模板字段（`SideMode` 缺失或为 0，且 `RedValues`、`DirectionMasks` 为空）→ 返回 `None`。
2. 只要出现部分模板字段，缺 `SideMode/RedValues/DirectionMasks` 任一 → 报
   `内嵌 Bit 模板不完整，缺少：…`，不猜。
3. `SideMode` 必须是正整数；`RedValues` 必须是长度等于 `SideMode` 的正整数数组，否则报错。
4. `DirectionMasks` 必须是对象，键恰好为 `00/01/10/11`，四个方向去重后恰好是
   `North/South/East/West`（解析结果统一规范化为英文全称，本文与示例均写英文）。
5. `IsRedArrowCenter` 缺省按 False；给了就必须是 JSON 布尔值。
6. 按上游 `build_export_config` / `BitInputSection` / `BitResultSection` 的语义推导：

| IsRedArrowCenter | layout（左→右） | 红组挡位（物理左→右） | 蓝组挡位（物理左→右） | angle |
| --- | --- | --- | --- | --- |
| false | blue, angle, red | `RedValues` 原顺序 | `reversed(RedValues)` | `DirectionMasks` 原样 |
| true（上游 is_swapped） | red, angle, blue | `reversed(RedValues)` | `RedValues` 原顺序 | `DirectionMasks` 原样 |

上游前端里 `topDisplay=V`、`botDisplay=reversed(V)`，导出时 `RedValues=reversed(V)`；
因此默认蓝组在左时，蓝组是 `RedValues` 的逆序，而红组保持 `RedValues` 原顺序。
两侧关于中央方向位镜像对称，所以靠近中央方向位的槽位在两组中取相同的最大值。

**样例 `test.json`**：`SideMode=13`、`RedValues=[640,320,120,100,60,40,20,10,5,4,3,2,1]`、
`IsRedArrowCenter=false`、`DirectionMasks={"10":"West","11":"South","00":"North","01":"East"}`，结果：

- layout = `["blue","angle","red"]`，总位数 13 + 2 + 13 = **28**
- `blue_values = [1,2,3,4,5,10,20,40,60,100,120,320,640]`
- `angle = {"10":"West","11":"South","00":"North","01":"East"}`
- `red_values = [640,320,120,100,60,40,20,10,5,4,3,2,1]`
- `!!pc rom test 0 1 East` 的分段位串为 `1000000000000 01 0000000000000`（`pick` 输出的分段串带空格；`flat` 为连续 28 位）

**边界**：推导只依赖导出格式，不能保证每门炮的物理布线都与之相符；
显式 `rom` 永远优先。ROM 无序、红蓝交错或中央方向位位置不同的强加载炮必须显式写 `rom`。
这些结论只适用于强加载炮；弱加载炮的实物标定和限制见 5.6。`DirectionMasks` 只保留为强加载旧模板的两位方向选通语义，不参与弱加载方向。

### 5.3 强加载炮挡位拆解（旧 DP）

`decompose(count, values)` 是**子集和动态规划**：`dp[s] = (位数, 下标元组)`，
要求每个挡位至多用一次；目标是最少位数；位数相同时取字典序更小（更靠前）的下标元组。
返回下标列表（升序）；无解返回 `None`；`count = 0` 返回 `[]`。

为什么不用贪心：挡位集合不保证"大的一定能凑出来"。例如 `[4, 3]` 凑 6，贪心先拿 4 后
剩 2 失败；`values=[4,3,1]` 类的情形更常见。DP 的代价可忽略（挡位 11~16 个）。

`decomposition_text(count, values)` 把结果渲染成 `20+1`（按数值从大到小），给聊天栏看。

这条 DP 只用于旧 `RomLayout`（强加载炮，及弱加载炮显式旧 `rom` 的兼容路径）；弱加载炮的 `WeakLoadRom` 走 5.6.3 的两阶段降序稳定贪心，不用 DP。

### 5.4 拼装与分派

`build(rom, red, blue, direction, vertical=0)` 同时服务两套模型：

1. `vertical != 0` → 先抛 `CannonError`（没有竖组位定义；弱加载也拒绝，宁报错不静默错位）
2. 若 `isinstance(rom, WeakLoadRom)` → 转入 `_build_weak()` 并返回 `WeakRomResult`（算法见 5.6.3）；
   旧 `RomLayout` 不进入这条分支
3. 强加载炮在红、蓝挡位表上分别 `decompose`；无解 → 抛 `CannonError`（消息带上数量和挡位表）
4. 按 `layout` 逐段生成 `(段名, 挡位值列表, 每位 0/1, 拼好的字符串)`；
   angle 段取 `rom.angle_bits_for(direction)` 的两个字符
5. 强加载炮返回旧 `RomResult`：`sections`、`flat`（全串无分隔）、`grouped`（段间空格）。
   1.3.1 起没有重写 `RomResult`、`decompose` 或旧 build 的位选择逻辑，避免强加载旧路径回归；弱加载两阶段只在 `isinstance(rom, WeakLoadRom)` 分支。

### 5.5 强加载炮示例（Magnolia，方案 1）

```
蓝 21 → decompose → 20 + 1 → 下标 5,1
blue_values = [320, 1, 10, 640, 2, 20, 3, 4, 40, 80, 160]
bits        =  0   1  0   0   0  1  0  0  0  0  0
angle East  → "10"
red 0       → 全 0（11 位）
flat  = 01000100000 10 00000000000   (24 位)
```

### 5.6 弱加载炮（Accumulation）与实物 ROM（1.3.1 起）

这一节同时记录**上游可证实语义**、**成品蓝图告示牌的实物证据**和**本插件的扩展**。三者不能混为一谈：
上游只算倍率模板与一对方向位；本插件额外把结果整理成可照摆的分层实物柱位，而这份实物模型只来自炮定义里显式写出的 `weak_rom`。插件代码不内置任何炮的实物标定；1.3.0 初版曾内置的 360 标定已在 1.3.1 移除，此后不存在内置标定、预置表或按文件名/模板数值/配置字段自动匹配的路径。360 现在只以 `examples/` 里两份显式可复制的示例文件存在，不会自动套用到任意炮。

#### 5.6.1 为什么不能只反转 RS 的模板数组

只读核查的上游副本为 `addre98/PearlCalculatorRS` main（当时提交 `a806d0f`，版本 3.0.2）：

- `CannonMode` 有 `Standard` 与 `Accumulation`。核心物理只有一处模式差别：`generate_candidates` 中
  仅当 `max_tnt > 0 && mode != Accumulation && !has_vertical && max(r,b) > max_tnt` 才过滤；
  其余反解、±5 邻域与一次齐射闭式验证完全复用。源码没有逐 tick 弱加载实体/复制物理。
- 上游 UI 的 `BitCalculationPanel` 对红、蓝**各自**调用同一个 `decodeWithMultiplier(values, M, target)`：
  先按 `权重 × M`（缩放后）降序稳定贪心，再拿整数余数调 `decode_bit_value`。红蓝独立取各自倍率位，
  没有独立蓝色倍率模板或因子。
- `BitCalculationResult.direction` 只有一对 `[bool;2]`；`DirectionMasks` 是两位位型→方向的模板表。
  `IsRedArrowCenter` / `IsSwapped` / `MultiplierIsSwapped` 在现有前端只切换上下行颜色主题，
  不是实物层坐标。上游未实现 ROM 柱序、四位方向或倍率字段的“神秘代码”往返。
- 上游 v3.0.2 仅有常规 trace 等测试，未见 Accumulation/倍率真实累积的单元或实测证据。

实物侧，本次只读解析了用户成品炮目录里 `.litematic` 的告示牌（gzip NBT，只读，不改蓝图）：

- 360FTL-ELEVATE、Cecilia-320FTL、Lavandula-320FTL 的告示牌都写明**上红下蓝**，每个方向是红 2 位 + 蓝 2 位。
  三种炮的方向真值表并不完全相同，不能从 `DirectionMasks` 或一个旋转/XOR 公式推出来。
- 实物可行柱顺序/分段各不相同：360 是 标准→方向→倍率；Cecilia 是 方向→标准→倍率；
  Lavandula 的方位列夹在数值列中间，且数值牌出现两个 `10`（疑似笔误/特殊标定，未证实）。
- 只有 360 同时具备原始 RS 配置与完整可交叉验证的蓝图告示牌标定。其 `RedValues` 和、倍率、牌面贡献、
  `MaxTNT` 精确闭合，因此把它整理成 `examples/360FTL-ELEVATE.cannon.json` 的显式 `weak_rom` 示例；它只是不会自动套用的可复制显式示例，不是程序内置数据。不把 Cecilia/Lavandula 未核实的牌面写成示例或标定。
- 标定证据是“牌面柱序/方向/分层 + 数值闭合”，**没有逐根追踪红石接线，也未完成服务器实机验证**。
  若实物与示例不同，按实物修改该炮自己的 `weak_rom`；若发现示例表错，直接改示例并补回归。插件不读取 `.litematic`，也不会用示例去替换用户配置。

#### 5.6.2 配置层：`Cannon` / `WeakLoadRom` 与显式 `weak_rom`

`cannon_data.py` 的相关实现：

- `is_accumulation_config(cfg)`：`Mode` 去空白、转小写后为 `accumulation` 即弱加载（键名经 `_pick` 也接受 camelCase/snake_case）。`Cannon.mode` 取 `'Accumulation'` 或 `'Standard'`，只读属性 `is_accumulation` 供 solver 判断。
- `_OFFSET_SCALE = 10**12` 与 `_precise_sub(a,b)`：先各乘 1e12 四舍五入再相减、除回。`Cannon` 读取
  可选 `Offset.X/Z`（数值转 float，须有限），对四角 TNT 与 `VerticalTNT` 的 x/z 各做 `corner.x-offset_x`、
  `corner.z-offset_z`；珍珠 Position/Motion 不动。360 的 Offset=-0.135 使四角由 0.49/-0.76 归一为 ±0.625（这是测试夹具里原始配置的数值，不是程序常量）。
  这是按上游 `normalize_config` 的精确减 Offset 语义，不涉及上游旧模板的 legacy 布局补偿。
- Accumulation 的 `max_tnt` 取炮定义 `max_tnt` 或 RS `MaxTNT`，缺省 0；只作显示/参考。Standard 仍走旧默认 1280
  与正上限截断逻辑。`max_vertical_tnt` 只从炮定义读 `data.get("max_vertical_tnt")`（缺省 None），代码不自动读配置里的 `MaxVerticalTNT`；当前示例没有竖组。
- `WeakLoadRom(raw)` 是项目自有数据模型，不是 RS 字段，只由炮定义的 `"weak_rom": {...}` 显式构造。插件代码里没有任何具体炮的内置实物标定表或按配置签名匹配的自动回退，`examples/` 中的显式示例不会自动生效；`WeakLoadRom.provenance` 固定为字符串 `显式 weak_rom`。

| `weak_rom` 字段 | 解析后语义 / 校验 |
| --- | --- |
| `upper`,`lower` | 默认 `red`,`blue`；各自只能是 `red` 或 `blue`，且两者必须不同（一红一蓝），目前只支持两层两色。决定哪一色是上层/下层、`upper_bits/lower_bits` 取哪一层 |
| `factor` | 默认 1；必须是 1~2^32−1 的整数（非 bool、非浮点）；只乘到倍率柱贡献，标准柱贡献就是权重本身 |
| `columns` | 必须是非空数组，按实物从左到右**逐柱**给，不要求同角色连续；插件按数组下标 1 起始编 `number`。每项必须是对象，`role` 只能是 `standard/multiplier/direction`，未知即错；至少一根方向柱，且至少一根非方向（TNT 权重）柱 |
| `standard` 列 | 必须同时给 `red`、`blue` 的严格正整数权重（1~2^32−1，非 bool/浮点）。每色把所有 standard 权重升序后从 `reach=0` 做连续覆盖：若某档 `w > reach+1` 报缺口，否则 `reach += w`；因此首项必须为 1、允许重复（360 有两个 80）。两色分别检查 |
| `multiplier` 列 | 必须同时给 `red`、`blue` 的严格正整数权重（1~2^32−1），且该色 `weight × factor ≤ 2^32−1`，否则报超 u32；不要求二进制、不要求从 1 连续，具体目标是否凑得出由实际编码检查 |
| `direction` 列 | 不填权重，只给可选 `label`。省略时按方向柱出现顺序编 `BIT{n}`（n 从 1 起，只数 direction 列）；给了必须是非空字符串（strip 后非空），存为列标签和 `number`；每根方向柱在上下两层各占一位 |
| `directions` | 必须是对象；规范键为 ASCII 英文全称 `North/South/East/West`（解析时大小写不敏感并去首尾空白，解析后统一成规范英文键），四方向必须给全且各一次；同一方向以不同别名重复给出也报错。旧文件的汉字别名只在解析层为兼容保留，不用于命令、不再宣传，新配置请写英文全称。每项必须是含 `red`、`blue` 的对象，两值各是长度等于方向柱数的数组，每元素只能是整数 0 或 1（非 bool、非字符串）。每个方向把 `red` 全部位后接 `blue` 全部位得到完整码（360 每色两位，所以是四位），四个方向的码必须互不相同，否则报 `四位编码完全相同，无法区分方向` |
| `max_tnt` | 可选；给了必须是非负整数（非 bool）。`WeakLoadRom.max_tnt` 只保存作标定参考/显示，不参与编码、不限制贡献，也不替代权重容量；可省略 |

`WeakLoadRom` 关键接口：`count_role(role)`、`column_count`（柱数 N）、`total_bits = 2N`、
`weights_for(color, role)`（按物理列序取该角色该色权重）、`max_tnt_for(color)`（该色全激活容量 =
标准权重和 + factor × 倍率权重和，只作诊断，不代表两阶段贪心一定能补齐任意目标）、`describe()`（如 `弱加载 上红下蓝 标准12+方向2+倍率9=23柱(46位)`）。
实例还设置 `is_weak=True`、`derived_from_bit_template=False`、`provenance="显式 weak_rom"`；不携带具体炮名称或内置表标识。

`Cannon.__init__` 的 ROM 选择逻辑（按当前源码的实际分支）：

1. `weak_rom` 与旧 `rom` 同时存在即报 `weak_rom 和旧式 rom 不能同时填写；弱加载实物布局只用 weak_rom`。判断的是 `is not None`：旧 `rom` 即使是空对象 `{}` 也冲突；两个字段都没有/为 null 时不算冲突。
2. 弱加载炮（`is_accumulation`）：
   - 有显式 `weak_rom` → `self.rom = WeakLoadRom(explicit_weak)`。
   - 没有 `weak_rom`，但有**非空真值**的显式旧 `rom` → `self.rom = RomLayout(explicit_rom)`。这是给过去把 Accumulation 按旧式两位布局写的配置留的兼容：仍是旧 DP 分解、旧 `RomResult` 和旧渲染（旧输出里的“打角器”就是这条旧路径），不代表弱加载实物标定；`{}` 是假值，会落到下一分支。
   - 都没有 → `self.rom = None`，并写入 `rom_missing_reason`：说明这门弱加载炮没有配置实物 ROM 标定（`weak_rom`），计算器配置里的 Bit/倍率模板不是实物柱序、插件不会据此猜测，仍可 `!!pc calc`；要生成 ROM 请在炮定义写 `weak_rom`，可参考 `examples/360FTL-ELEVATE.cannon.json`。不会回退到任何内置表或模板推导。
3. 强加载炮（`Standard`）：
   - `explicit_weak is not None` → 抛 `CannonError("weak_rom 只适用于 Mode=Accumulation 的弱加载炮")`。
   - 否则有非空真值的显式旧 `rom` → `RomLayout(explicit_rom)`，显式优先。
   - 否则 `RomLayout.from_bit_template(cfg)`；返回 `None` 则抛旧文案「炮定义省略了 rom，而计算器配置没有可用的内嵌 Bit 模板…」，否则使用推导结果（`derived_from_bit_template=True`）。

**插件代码里没有任何内置实物标定可命中**：`Cannon` 与 `WeakLoadRom` 里没有具体炮的标定常量、预置名或内置回退函数，也不看文件名。原始 `360FTL-ELEVATE.json` 单独加载（即使它带 `RedValues`、`MultiplierValues`、`Multiplier=1360`）时 `rom=None`；回归还把它的 `Multiplier` 改成 640，验证模板数值变化既不会命中任何标定也不会导致加载失败。只有把 `examples/360FTL-ELEVATE.cannon.json` 与 `examples/360FTL-ELEVATE.json` 一起复制到 `cannons/`，由炮定义的显式 `weak_rom` 才能生成 360 示例的位串。

`load_cannons` 第二遍：未被引用的纯配置若为 Accumulation，即使没有任何 Bit/倍率模板也以
`Cannon(path, {'calculator': fname}, defaults)` 加载（Lavandula 属于此类，最终 `rom=None`，仍可解算）。
强加载纯配置仍要求可推导内嵌 Bit 模板，否则按旧逻辑记错误并跳过。

#### 5.6.3 编码：`_select_weak_color` / `_build_weak` / `WeakRomResult`

`rom.build` 在竖组检查后分派 `_build_weak(rom, red, blue, direction, vertical)`。先校验红、蓝 TNT 为严格非负 int
（非 bool；负数、布尔、浮点都抛错）；`direction` 必须是 `rom.directions` 的规范英文键（`rom.build` 不做别名归一；手动命令只接受 ASCII 英文全称，并在调用前归一成规范键）。红、蓝分别独立调用
`_select_weak_color(rom, color, target, label)`：

```text
remaining = target
对 multiplier 物理列按 -(weight × factor) 降序稳定排序（同值保留从左到右的物理列序）：
    若 remaining >= cost: 选该列; remaining -= cost
余数传给 standard 物理列，按 -weight 降序稳定排序（同值同样保留物理列序）：
    若 remaining >= weight: 选该列; remaining -= weight
若 remaining != 0 或 选中贡献之和 != target: 抛 CannonError，整次失败
```

倍率贡献是 `weight × factor`，**不是把 TNT 数除以 factor 后的商直接选位**；factor 不必等于标准总和。factor 只来自 `weak_rom.factor`（缺省 1），程序不读计算器配置的 `Multiplier` 当作倍率因子。
标准两个 80 权重相同，稳定排序使“只用选一个 80”时命中物理列序更靠前的 80 柱（360 为第 6 柱而非第 7 柱）。
`choices[color]` 保存 `multiplier`/`standard` 的选中列表（每项含 `column_index`、`column` 物理柱号、`weight`、`tnt` 贡献）
及 `multiplier_total`、`standard_total`、`remainder=0`。

失败文案形如 `红组 696321 无法用 weak_rom 的两阶段挡位精确表示：倍率位抵扣 694960 后余 1361，标准位再抵扣 1360，仍差 1（请检查倍率因子/权重，或该颜色是否超出这组 ROM 的容量）`；若两阶段贡献之和与目标不一致（正常不可达的内部防御）另抛「…的弱加载位贡献核对不一致（内部错误）」。
成功才构造 `WeakRomResult`（`is_weak=True`）：保存 `rom/red/blue/direction/vertical/columns/choices`。
`columns` 每一项是一根实际物理柱，字段 `number`、`role`、可选 `label`、`red_bit`、`blue_bit`、`upper_bit`、`lower_bit`、
`red_weight`、`blue_weight`、`red_tnt`、`blue_tnt`。方向列的位直接取 `rom.directions[direction][color]`，
按方向柱出现顺序填；它的权重为 `None`、TNT 贡献为 0。非方向列（standard/multiplier）只在该色选中该柱时该层位为 1 并填贡献，否则为 0；同一根柱的红层与蓝层可以同时为 1（例如两边都选 256 倍率柱），互不影响。
属性 `red_bits/blue_bits` 是各层按物理柱序的位串；`upper_bits/lower_bits` 按 `rom.upper/lower` 取层；
`flat = upper_bits + lower_bits`（先完整上层再完整下层），`grouped` 中间加空格，`section(name)` 返回 `None`。

#### 5.6.4 360FTL-ELEVATE 示例标定与数值自检

以下数值只属于 `examples/360FTL-ELEVATE.cannon.json` 这份显式示例，不是程序内置常量，也不适用于其他炮。物理柱从左到右共 23 根，每根上红下蓝各一位，总 46 位。内部 `columns` 顺序即下表：

| 物理列 | 角色 | 红、蓝该列权重 | 说明 |
| --- | --- | --- | --- |
| 1–12 | standard | `[1,2,3,4,100,80,80,40,20,10,680,340]` | 等于 RS `RedValues` 的逆序（上游 UI `side_values`） |
| 13–14 | direction | BIT1、BIT2 | 每列上下各一位；不是强加载旧布局的一对共享两位 |
| 15–23 | multiplier | `[256,128,64,32,16,8,4,2,1]` | 等于 RS `MultiplierValues` 原序；各贡献再 ×1360 |

360 方向表（每格红两位在前、蓝两位在后；列头顺序 BIT1、BIT2）：

| 最终方向（插件按英文全称输出） | 红 BIT1,BIT2 | 蓝 BIT1,BIT2 | 四位编码（红+蓝） |
| --- | --- | --- | --- |
| North | 1,1 | 0,1 | `1101` |
| South | 1,0 | 0,0 | `1000` |
| East | 0,1 | 0,0 | `0100` |
| West | 1,1 | 1,0 | `1110` |

RS 360 原始 JSON 自带的 `DirectionMasks={"10":"East","11":"South","00":"North","01":"West"}` 是强加载旧式两位方向选通模板（旧称打角器模板），
既不是上表红组也不是蓝组，更不是四位合写；弱加载不走 `DirectionMasks`，只查 `weak_rom.directions`。

算术：示例 `factor=1360`，标准权重和 `1360`，倍率权重和 `511`，每层全激活 `1360 + 1360×511 = 696320`，与这份原始配置的 `MaxTNT` 数值一致。`factor=1360` 是按用户配置实际的 `Multiplier=1360` 填进 `weak_rom.factor` 的，程序不会从计算器配置自动读取它；`696320` 只是这份示例的容量（`max_tnt_for(color)` 按权重与 factor 算出），没有硬编码进求解或编码逻辑，其他炮以各自 `weak_rom` 为准。

- 红 `99999`：倍率降序先选 `64,8,1`，贡献 `87040+10880+1360=99280`，余 `719`；标准再选 `680,20,10,4,3,2=719`，
  完成闭合。物理标准位 `011100001110`（第 2/3/4/9/10/11 列）、East 的红位 `01`、倍率位 `001001001`（第 17/20/23 列）；
  上层红 `01110000111001001001001`；蓝 0 → 下层全 0。整串即上层后接 23 个 0。
- `348160`：倍率仅选 `256`（列 15），贡献 `348160`，余 0，标准位全 0。`348500`：倍率 `256` 余 `340`，
  标准选 `340`（列 12）。红蓝各自选自己的，如红 `348500`、蓝 `348160` 时两层倍率/标准位不同。
- 每色 `696320`：倍率全 9 位贡献 `694960`，余 `1360`，标准全 12 位贡献 `1360`，总和闭合。
  方向不因此全为 1：例如 North 时下层蓝位是标准 12 个 1 + 方向 `01` + 倍率 9 个 1。
- `696321`：倍率抵扣 `694960` 余 `1361`，标准抵扣 `1360` 仍差 1，抛错且不输出 ROM。
- 其余方向/归零检查：South 红位 `10`、蓝位 `00`；West 红位 `11`、蓝位 `10`；North 红位 `11`、蓝位 `01`，与上表一致。红蓝目标为 0 时标准/倍率位全 0，
  但方向位仍按目标方向填（如上表：South 红 BIT1=1；East 红 BIT2=1；North 红两位=1、蓝 BIT2=1；West 红两位=1、蓝 BIT1=1），不会因 TNT 为 0 而清零。

`examples/360FTL-ELEVATE.cannon.json` 用显式 `weak_rom` 原样写出上述 23 列与方向表，`examples/360FTL-ELEVATE.json` 是配套的原始 RS 配置；两个文件一起复制到 `cannons/` 即可直接使用。炮定义的 `note` 写明原炮作者 **Sea_Of_StarS丶** 与参考 B 站视频 `https://www.bilibili.com/video/BV1H4Fcz9EiT`，`!!pc info 360FTL-ELEVATE` 会显示该署名。回归测试把这两份示例放进临时目录走正常 `on_load`，确认来源是 `显式 weak_rom`、23 柱/46 位、factor 1360、四方向表与生成位串一致；另测只放原始 `360FTL-ELEVATE.json` 时 `rom=None`、`list/info` 只标仅计算、`rom` 命令明确失败。其他保留的示例：`examples/Magnolia-640FTL.cannon.json` + `examples/Magnolia-640FTL.json` 是强加载炮显式旧 `rom` 示例。带内嵌 Bit 模板的强加载炮纯配置示例 `test.json` 在 `tests/fixtures/` 中（不在 `examples/`，README 4.3 以它为推导样例）。
显式格式可表达任意角色交错的柱；自拟 `TOY_RAW` 回归（上蓝下红、红蓝权重不同、标准/方向/倍率交错）验证渲染保持真实
物理顺序而非按角色重排。

#### 5.6.5 显示、错误边界与回归

- `_render_rom` 最前判断 `res.is_weak`，弱加载走 `_render_weak_rom`；旧路径不动。新渲染先给标题（含 `弱加载`、方向、红蓝数），
  再逐色显示 `倍率位 64×1360 + ...（贡献）；标准位 ...（贡献）`，0 时写 `无（0）`；随后方向红蓝各位与四位（红+蓝）。
  `ROM 柱序（上层红｜下层蓝，从左到右，共23柱）` 后只合并**相邻同角色**为一段，显示该段柱号、权重（红蓝不同则分别列红权/蓝权）、
  倍率因子，以及 `上层红/上层蓝`、`下层红/下层蓝`（按 `rom.upper/lower` 着色）的位串。末尾整串 `flat` 为上层后下层，
  `RAction.suggest_command(res.flat)` 可点击进聊天栏；它是方便复制的连续位串，照摆语义仍以分段物理柱序为准。
- `cmd_pick` 在拿到结果后先检查 `sess.cannon.rom is None`，若是则回复 `生成 ROM 失败：{rom_missing_reason}` 并返回；
  `cmd_rom` 方向解析后同样检查。这样无标定弱加载炮在计算后的 pick 也不会把 `None` 传给 build 崩溃。
- `cmd_list`：强加载炮仍用旧 `describe()`（如 `蓝11位+角2位+红11位=24位`）；弱加载有显式 `WeakLoadRom` 时显示新 `describe()`（如 `弱加载 上红下蓝 标准12+方向2+倍率9=23柱(46位)`）；`rom=None` 的弱加载显示 `仅计算·未配置弱加载 ROM`。Accumulation 若走显式旧 `rom` 兼容，仍按旧 `RomLayout.describe()` 显示，不带弱加载实物标识。
- `cmd_info`：弱加载 `rom=None` 显示 `计算模式  弱加载（Accumulation）`、`ROM 状态  未配置（仅弹道计算）` 与 `说明  {rom_missing_reason}`（其中点名 `weak_rom`、指向 `examples/360FTL-ELEVATE.cannon.json`）；
  `WeakLoadRom` 显示 `计算模式  Accumulation（弱加载）`、`ROM 排布`、`ROM 来源  显式 weak_rom`、实物分层、按相邻同角色合并的逐段权重与柱号（方向列显示列标、倍率段注明每档 ×factor）、四方向红蓝各位与四位码、各色 `理论最大 TNT`（`max_tnt_for`），`weak_rom.max_tnt` 有值时另显示 `标定参考 MaxTNT ...`（与权重和不一致时注明仅参考）；
  强加载旧 `RomLayout` 保留旧信息（位置、初速、默认角、排布、挡位表、旧式方向位映射），内嵌模板推导时显示来源。尾部对弱加载将上限标为 `MaxTNT(仅参考，弱加载解算不按它截断)`，强加载仍为 `最大TNT`；`note` 非空会追加显示（360 示例的作者与视频即来自 `note`）。
- 回归在 `tests/test_weak_load.py`，由 `tests/test_plugin.py` 的 main 延迟导入调用；1.3.3 实跑 `tests/test_plugin.py` 共 **289 项 PASS、0 FAIL**（旧强加载流程 54 + 弱加载/帮助页/方向解析 235）。弱加载与帮助页部分覆盖：
  帮助页 `!!pc`/`!!pc help` 一条消息 9 行与同行说明；只放原始 360 配置时 `rom=None`、Offset 归一、`info` 不伪造 ROM、`list` 标仅计算、`rom` 明确失败；显式示例来源 `显式 weak_rom`、`note` 作者署名与视频、23 柱 46 位、权重/层序/方向表、`list/info` 输出；两阶段权重与重复 80 稳定取第 6 柱、红蓝独立、99999/348160/348500/696320/696321/0 贡献闭合与错误；四方向真值、英文大小写与首尾空白、点击事件 46 位整串、超容不输出；自拟交错与异层权重；`weak_rom` 互斥、Standard 拒绝及全部非法结构/权重/factor/方向表/max_tnt 校验；Accumulation 绕过 `MaxTNT`、显式 `max_tnt` 仍生效、Standard 同配置仍截断；改倍率（360 改 640）的未标定模板与真实 Lavandula 仅计算但 `calc` 可用、`pick`/`rom` 明确报错；360 示例 `calc`+`pick` 端到端。方向输入专项覆盖唯一 `GreedyText` 方向节点、ASCII 英文全称的大小写/首尾及全角空白、缺省与纯空白方向只报红字且不生成位串、汉字/拼音/缩写等拒绝提示、强加载 East 与 North 生成不同 24 位串、输出无汉字方位（详见 9.1、9.2）。强加载旧测试、显式 `rom`/内嵌模板回归保持全绿。
- 限制：弱加载只支持**显式** `weak_rom` 声明的两色上下层模型（`upper/lower` 一红一蓝，每柱上下各一位），不支持竖组（ROM 生成入口先报错）、斜向/多于四个基本方向，不自动读 `.litematic`、不自动猜柱序、层序或方向码；解算物理仍是上游一次叠加的自由飞行，不等同逐 tick 弱加载模拟；所有方向表、层序、权重与 factor 须以实物标定和实际服务器测试为准，本轮未做真实游戏内实测。
---

## 6. 配置系统

### 6.1 目录布局

```
config/pearl_calculator_mcdr/
├── config.json                插件配置（MCDR 自动生成，带默认值）
└── cannons/                   可配置（config.cannon_dir）
    ├── test.json                       带内嵌 Bit 模板的强加载炮纯计算器配置 → 直接加载为炮 test
    ├── Magnolia-640FTL.json            被炮定义引用的强加载计算器配置 → 不重复加载
    ├── Magnolia-640FTL.cannon.json     强加载炮定义（含 "calculator" 字段和显式旧 rom）
    ├── 360FTL-ELEVATE.json             原始弱加载配置：单独放只计算、rom=None；与配套 .cannon.json 一起放才有显式实物标定
    ├── 360FTL-ELEVATE.cannon.json      可复制的弱加载炮定义示例（显式 weak_rom；来自 examples/）
    └── Lavandula-320FTL.json           仅计算型弱加载纯配置（无 ROM 模板也加载）
```

`load_cannons(directory, defaults)` 是两遍扫描，单个文件出错只进 `errors`，不影响其他炮：

1. 第一遍读目录下全部 `.json`（按文件名排序），JSON 语法错误等直接收集；只保留顶层为对象的条目。
2. 再遍历条目，找出所有含字符串 `calculator` 的炮定义，用
   `os.path.normcase(os.path.abspath(os.path.join(os.path.dirname(path), target)))` 记入 `referenced`。
3. 第二遍按文件名加载：
   - 顶层含 `"calculator"`（即使不是字符串也按炮定义处理）→ `Cannon(path, data, defaults)`。
     强加载：显式旧 `rom` 优先；省略或空对象回退 `RomLayout.from_bit_template(cfg)`，推导失败抛明确的
     `CannonError`；填了 `weak_rom` 直接报只适用于弱加载。弱加载：显式 `weak_rom` → `WeakLoadRom`；
     显式非空旧 `rom` → 兼容旧 `RomLayout`；都没有得到 `rom=None`，仍正常加载（见 5.6.2）。不查询任何内置标定。
   - 纯计算器配置且其绝对路径在 `referenced` 中 → `continue`，避免同一门炮重复加载。
   - 未被引用的纯配置但 `Mode=Accumulation` → 直接 `Cannon(path, {"calculator": fname}, defaults)` 加载，
     **不要求** `SideMode/RedValues/DirectionMasks` 或倍率字段；炮名取文件名去扩展名。纯配置没有 `weak_rom` 字段，
     所以 `rom=None`、只算弹道（360 原始配置和 Lavandula 都走这条）；要出实物 ROM 必须另写炮定义显式 `weak_rom`。
   - 其余未被引用的纯配置 → 用 `RomLayout.from_bit_template(data)` 探测；返回 `None` 表示没有可用模板，
     在 `errors` 里记一条「未加载——这是计算器配置，但没有可取用的内嵌 Bit 模板…」并跳过（不再静默消失）。
     有模板则 `Cannon(path, {"calculator": fname}, defaults)`：炮名取文件名去扩展名，ROM 按内嵌 Bit 模板自动推导（仅强加载旧路径）。
   - `enabled: false` 跳过；成功加载按 `cannon.name` 放入结果字典（重名时后者覆盖，这是既有行为）。
4. 注释：标准 JSON，不能写注释；`note` 字段可以当备注。

### 6.2 炮定义字段

见 README 的表。加载器额外行为：

- `name` 缺省用文件名（去扩展名）。
- `aliases` 逐个小写匹配；`matches()` 大小写不敏感。
- `enabled: false` 跳过该炮。
- `calculator` 可以是同目录文件名，也可以是内联对象。
- `rom` 可选（强加载炮旧式布局，或弱加载炮的显式旧 `rom` 兼容）：显式给出则完全以它为准（`derived_from_bit_template=False`）；强加载炮省略或给空对象时从配置内嵌 Bit 模板推导（见 5.2）。Accumulation 不自动走此推导。对弱加载炮，非空旧 `rom` 只沿用旧 DP/旧渲染，不代表实物标定。
- `weak_rom` 可选（仅 `Mode=Accumulation`，项目自有格式，也是弱加载实物 ROM 的唯一来源）：完整格式见 5.6.2 与 `examples/360FTL-ELEVATE.cannon.json`。
  与旧 `rom` **互斥**（同时出现即报错，旧 `rom` 为空对象 `{}` 也算）；在强加载炮中出现报错。
  不写 `weak_rom`（且没有兼容用的旧 `rom`）时 `cannon.rom` 为 `None`、`rom_missing_reason` 说明原因，仍可解算；插件不会按文件名或模板数值补一份标定。
- 直接加载的纯配置炮名取文件名；`pearl_x/pearl_z` 取配置里的 `Pearl.Position.x/z`（通常为 0）；
  `max_distance/max_ticks/version` 使用插件默认值（默认 50 格 / 10000 tick / Post1212），
  纯配置本身不能设置这些；要覆盖就写一个按模式省略对应 ROM 字段的炮定义指向它。
- `version` 只能是 `Legacy / Post1205 / Post1212`，否则报错。
- `max_tnt`：Standard 缺省取炮定义值或配置 `MaxTNT`（再缺省 1280）并用于候选过滤；Accumulation 缺省取炮定义/配置值或 0，
  **仅显示参考**，不截断解算（见 4.3/5.6）。仍可显式传 `max_tnt` 给求解器作测试/高级限制。
- `max_distance / max_ticks / version` 缺省来自插件 `config.json` 的 `default_*`。

### 6.3 计算器配置的容错读取

计算器导出的键是 PascalCase（`Pearl`、`NorthWestTNT`、`DefaultRedTNTDirection`），
但经过分享码、网页面板或手抄后可能变成 camelCase / snake_case。
`_pick(d, *keys)` 先按候选名精确查，再统一去掉下划线和大小写后查，三种写法都能读。
需要读的键：`Pearl.Position/Motion`、四个 `*TNT`、`DefaultRed/BlueTNTDirection`、
`MaxTNT`、可选 `VerticalTNT`。弱加载另读 `Mode`（规范化后是否 `accumulation`）、可选 `Offset.X/Z`
（数值转有限 float，默认 0，仅按 `_precise_sub` 平移 TNT 四角与竖组 x/z）。强加载炮的旧内嵌模板读取
`SideMode/RedValues/DirectionMasks/IsRedArrowCenter`（见 5.2）。计算器配置里的 `RedValues`/`MultiplierValues`/`Multiplier`
不用于构造弱加载实物 ROM，也不提供 `factor`：弱加载的 `upper/lower/factor/columns/directions` 全部来自炮定义里显式写出的 `weak_rom`（见 5.6.2）。

`_vec` 校验 X/Y/Z 都存在并转 float；任一缺失抛 `CannonError`。`weak_rom` 结构校验失败也直接抛
`CannonError`，由加载器收进该文件错误，不影响其他炮。

### 6.4 校验清单（`CannonError` 消息）

| 触发 | 消息片段 |
| --- | --- |
| 非 JSON | `JSON 语法错误` |
| 缺 calculator / 文件不存在 | `缺少 calculator` / `找不到计算器配置` |
| 缺 Pearl / Position / Motion | `计算器配置缺少 Pearl` 等 |
| 缺四角 | `计算器配置缺少 NorthWestTNT` 等 |
| 默认方向非法 | `默认红组方向 非法：...` |
| rom 结构错 | `rom.layout 必须是非空数组` / `未知段` / `重复段` |
| `weak_rom` 与旧 `rom` 同时存在 | `weak_rom 和旧式 rom 不能同时填写；弱加载实物布局只用 weak_rom` |
| 强加载炮写了 `weak_rom` | `weak_rom 只适用于 Mode=Accumulation 的弱加载炮` |
| `weak_rom` 非对象/upper,lower/factor/columns 不合法 | `weak_rom 必须是对象` / `weak_rom 的 upper/lower 只能是 red 或 blue` / `weak_rom 的 upper 和 lower 必须分别是红、蓝两层` / `weak_rom.factor 必须是 1~4294967295 的整数` / `weak_rom.columns 必须是非空数组（从第 1 柱起按实物顺序填写）` |
| `weak_rom.columns[i]` 不合法 | `必须是对象` / `role 只能是 standard/multiplier/direction` / `label 必须是非空字符串` / `…red/blue 必须是 1~4294967295 的正整数权重` / `…×factor=… 超过无符号 32 位上限 4294967295` / `weak_rom 的{红/蓝}层标准位有缺口：当前最多连续到 …，下一档却是 …` |
| `weak_rom.columns` 缺角色 | `至少要有一列 role=direction（每层一位）` / `没有 standard/multiplier 的 TNT 权重列` |
| `weak_rom.directions` 不合法 | `必须是 North/South/East/West 到红蓝位元的对象` / `含未知方向` / `重复给出方向` / 某方向缺 red/blue / 位长不等于方向柱数 / 位只能是整数 0 或 1 / `四位编码完全相同，无法区分方向` / `必须给全...缺少` |
| `weak_rom.max_tnt` 非法 | `weak_rom.max_tnt 必须是非负整数` |
| layout 含 blue/red 但列表空 | `没给 rom.blue 挡位列表` |
| angle 不全或方向非法 | `rom.angle 必须给全...` / `方向非法` |
| 模板字段缺失 | `内嵌 Bit 模板不完整，缺少：...` |
| SideMode 非正整数 | `内嵌 Bit 模板的 SideMode 必须是正整数` |
| RedValues 非数组/长度不符/值非法 | `RedValues 必须是数组` / `SideMode=...与 RedValues...必须一致` / `RedValues[i] 必须是正整数` |
| DirectionMasks 非对象/缺项/方向重复或非法 | `DirectionMasks 必须是对象` / `必须恰好给全...` / `四个映射必须分别指向...` |
| IsRedArrowCenter 非布尔 | `IsRedArrowCenter 必须是 true/false` |
| 强加载炮定义省略 rom 且配置无模板 | `炮定义省略了 rom，而计算器配置没有可用的内嵌 Bit 模板...` |
| 强加载炮纯配置无模板（非报错而是跳过提示） | `未加载——这是计算器配置，但没有可取用的内嵌 Bit 模板...`（弱加载纯配置不报此错，见 6.1） |
| Accumulation 没有显式 `weak_rom` 却生成 ROM（`pick`/`rom`） | `生成 ROM 失败：这门弱加载炮没有配置实物 ROM 标定（weak_rom）。计算器配置里的 Bit/倍率模板不是实物柱序，插件不会据此猜测；仍可 !!pc calc 解算 TNT。…可参考 examples/360FTL-ELEVATE.cannon.json`；`rom=None` 仍可计算弹道，要生成请在炮定义写 `weak_rom` |
| 弱加载两阶段凑不出余数/超容 | `红组/蓝组 N 无法用 weak_rom 的两阶段挡位精确表示：倍率位抵扣 ... 后余 ...，标准位再抵扣 ...，仍差 ...` |
| version 非法 | `version 只能是 Legacy/Post1205/Post1212` |

**单个文件坏掉不会影响其他炮**：`load_cannons` 捕获异常，收集到 `errors` 列表，
`reload_cannons` 逐条 `logger.warning`，`!!pc reload` 里也会 `reply` 给执行者。

### 6.5 热加载与旧目录迁移

- `!!pc reload`：重新读 `cannons/` 目录，替换模块级 `cannons` 字典；已打开的会话（`Session`）
  持有的是旧的 `Cannon` 对象，仍可继续 `pick`——不会引用到半新半旧的状态。
- 弱加载炮重载后：原来仅计算（`rom=None`）的旧会话 `pick` 仍按旧炮状态报 `生成 ROM 失败：...没有配置实物 ROM 标定（weak_rom）...`；
  新加的 `weak_rom` 不会追溯替换旧会话里的 `Cannon` 或已解出的 TNT 结果，需重新 `calc`。新配置本身可用新炮名重新计算。
- `on_load` 时 `_migrate_old_cannons`：如果 `config/pearl_cannon/cannons/` 存在且有 `.json`，
  而新的 `config/pearl_calculator_mcdr/cannons/` 为空，就把旧文件 `copy2` 到新目录并
  记一条日志；**只复制不删除**，失败只记 warning 不影响加载。

---

## 7. MCDR 集成层

### 7.1 生命周期

- `on_load(server, old)`：保存 `_server`（`PluginServerInterface`）、加载/保存 `config.json`、
  创建 `cannons/`、迁移旧目录、`reload_cannons`、`register_commands`、`register_help_message`。
  没有炮时记 warning 提示放置路径。
- `on_unload`：空。
- `on_info`：不用（不抓服务端输出）。

### 7.2 指令树

```
Literal('!!pc').requires(permission)
├── runs(cmd_help) / Literal('help')
├── Literal('list')
├── Literal('calc') → Text('cannon') → GreedyText('coords')
├── Literal('pick') → Integer('index')
├── Literal('rom')  → Text('cannon') → Integer('red') → Integer('blue') [→ GreedyText('direction')]
├── Literal('info') → Text('cannon')
└── Literal('reload').requires(admin_permission)
```

根节点与 `help` 共用 `cmd_help`：当前输出一条 `RTextList`，首行标题 `【珍珠炮计算器】` 与一句简介，
其后 8 条指令（`help`、两种 `calc`、`pick`、`rom`、`list`、`info`、`reload`）每条独占一显示行、指令与说明同行（共 9 行，≤10），无需按 `t` 展开聊天栏即可读完。
`!!pc` 与 `!!pc help` 调同一个 `cmd_help`、等价；回归逐行断言两种输入都只回复一条消息、恰好 9 行。详细弱加载用法仍在 README，欢迎页不展开以免超过 10 行。

**`!!pc rom` 的方向规则（1.3.3，强加载旧 `rom` 与弱加载 `weak_rom` 共用）**：方向是必填的最后参数，没有“省略时按默认方向补位”的规则。`cmd_rom` 先找炮并拒绝负的红/蓝数；随后若 `direction is None or not direction.strip()`（省略方向，或只写空格、全角空白、Tab），回复红字 `手动生成 ROM 必须写方向：North / South / East / West` 并 `return`，不生成 ROM、不补方向位，也不按 `default_red_direction`、默认红蓝 TNT 角或红蓝数量反推。否则按 `{k.lower(): k for k in DIRECTIONS}.get(direction.strip().lower())` 只接受 ASCII 英文全称 `North/South/East/West`（不区分大小写、去首尾空白），并归一到 `DIRECTIONS` 的规范英文键；汉字方向、拼音（如 `dong`）、缩写（如 `N`）、`NorthEast` 等其余输入一律回复红字 `方向只能是 North / South / East / West（英文，不区分大小写）` 并 `return`，同样不输出任何位串。校验通过后才检查 `cannon.rom is None`、调用 `rom.build`；`rom.build` 要求 `rom.directions` 含该规范英文键。`!!pc rom <炮> <红> <蓝>` 不再能省略方向；`calc`/`pick` 不需要也不能手填方向，朝向来自候选解算结果（`pick` 直接使用该结果）。`cmd_rom` 不传竖组；`pick` 会把解出的 `r.vertical` 传给 `rom.build`，非零会被 ROM 生成拒绝。`default_red_direction`/`default_blue_direction`（默认红蓝 TNT 角，如 `SouthEast`）仍只参与物理解算的角点选择，不是手动 ROM 的方向默认值。

**方向参数为什么仍用 `GreedyText`（1.3.2 沿革，1.3.3 更正结论）**：手动 `!!pc rom <炮> <红> <蓝> <方向>` 的方向仍是最后一个节点 `GreedyText('direction')`，接收剩余原文，由 `cmd_rom` 自己 `strip()` 并校验。1.3.2 曾把普通 `Text` 换成 `GreedyText`、试图让中文方向进入回调，并记载“线上报错是解析层把中文当紧邻非法数据”；**该根因与“修复中文”的结论已被 1.3.3 纠正**：真实 MCDR 2.15.7 与上游 `master` 的命令错误及翻译中都没有“参数后应有空格分隔，但发现了紧邻的数据”这类 Brigadier 文案，本机真实 MCDR 2.15.7 的普通 `Text` 也能接收中文；线上日志显示 1.3.2 成功加载，客户端式红字与插件方向拒绝并存，后续英文方向可以成功生成。1.3.2 日志中到达插件的个别输入未保留原文，因此无法确认是客户端、输入法还是补全模组改写或拦截了汉字方向，根因未最终定位。1.3.3 按用户授权采用纯英文兜底：不宣称修复了中文输入，也不再把节点类型当作根因结论；节点仍为 `GreedyText`，但只接受 ASCII 英文全称，汉字方向由 `cmd_rom` 回红字拒绝（见上）。

**为什么 calc 用 `GreedyText` 自己切分**：`!!pc calc 炮 x z` 和 `!!pc calc 炮 x y z`
分别是 2 个和 3 个数字，在命令树上做成两条分支会有歧义——解析器在读到第 2 个数字后
无法判断该收尾还是继续，容易出现奇怪的报错。把剩余部分整段交给处理器，`_parse_coords`
负责逗号替换、转 float、校验数量（只接受 2 或 3 个），错误消息也可控。

处理器签名：MCDR 的 `CommandCallback` 支持 1 个参数（只传 `source`）或 2 个（`source, context`）。
`cmd_help/list/info/reload` 用 1 参，`cmd_calc/pick/rom` 用 2 参（`cmd_pick` 用
`lambda src, ctx: ...` 包了一层）。

### 7.3 会话

`_sessions: Dict[str, Session]`，key 为 `src.player or '__console__'`。
`Session` 存 `cannon / results / target / dest_y / stamp`。读取时超过 1800 秒视为过期并删除。
`pick` 用 `sess.results[index-1]`，越界给提示。

### 7.4 线程与异常

- `cmd_calc`、`cmd_rom` 带 `@new_thread('PearlCannon-Calc' / 'PearlCannon-Rom')`：
  MCDR 的指令回调默认在服务器主线程链路里跑，重计算要丢到新线程，否则卡服务器。
  强加载旧解算本身约 30ms，地面模式最长 ~2s。弱加载默认不按 `max_tnt` 截断，1.3.0 开发期 Python 3.15 探针典型 y 截面约 20ms
  （360/Lavandula 探针见 4.6，1.3.1、1.3.2 与 1.3.3 未重新计时）；ROM 两阶段编码只是对 `weak_rom.columns` 的稳定排序和线性扫描（约 O(N log N)，360 为 23 根柱），随 `calc/rom/pick` 走线程或轻量输出，不是新的求解。
- `cmd_calc` 捕获异常、先 `reply` 中文错误提示（仅提示语言为中文，方向参数与方位输出仍为英文）再 `raise`：`reply` 让玩家知道失败，
  `raise` 让 MCDR 日志带上堆栈。
- 会话是进程内内存，重载插件/重启丢失。设计如此——解算便宜，重算即可。

### 7.5 聊天栏渲染

- 全部用 `RText / RTextList`，颜色只用 `RColor` 的小写枚举（`RColor.aqua` 等；
  大写成员会 `AttributeError`）。
- 所有玩家可见的方位统一为 ASCII 英文全称（`North/South/East/West`；默认角 `NorthEast/NorthWest/SouthEast/SouthWest`）。`calc` 方案行直接显示 `r.direction`（如 `East  蓝 21 红 0`、`North`），`pick` 复用同一渲染；`DIR_CN`/`LAYOUT_CN` 显示映射已删除，改为 `DIRECTIONS`。配置解析层为旧文件保留的别名兼容不参与渲染。
- 方案列表每条一行，末尾 `[选择]` 设 `RAction.run_command` → `!!pc pick N`；
  悬停挂在 `t=xxx` 这一段上，显示落点世界坐标、yaw、pitch。
- 强加载炮 ROM 输出（旧 `RomLayout` 路径，未改）：蓝组/红组各一段，先 `count = a+b` 的等式（`21 = 20+1`），再位串，
  括号里列挡位表；位串本身悬停显示"对应挡位"；`ROM` 那一行的 `grouped` 串带
  `RAction.suggest_command`，点一下把 `flat` 串放进聊天输入框。旧路径里 `angle` 段仍显示旧字段名“打角器”，格式为 `打角器 10 → East   (10→East)`：`10` 是两位方向位，箭头后的方向与括号内映射值均为英文全称（即本文所称强加载方向位/方向选通），不是弱加载方向位；`pick` 与手动 `rom` 走同一渲染。
- 弱加载 ROM 输出：`_render_rom` 按 `res.is_weak` 分派 `_render_weak_rom`。输出头（炮、方案、方向、红蓝数；方向标题与四位真值均为 ASCII 英文全称，如 `方向 East`）、
  每组两阶段等式（倍率 `权重×factor`、标准权重）、方向红蓝各位与四位；随后按**实物柱序**只合并相邻同角色段，
  分别画上/下层位串（上红下蓝或显式 upper/lower），末尾给先上层后下层的 `flat` 并提供 `suggest_command`。
  0 位仍显示（`无（0）`/整串 0），方向列的位不因 TNT 为 0 而消失。弱加载输出没有旧式“打角器”字段（回归断言弱加载渲染文本不含该词），方向只来自 `weak_rom.directions`，渲染只输出英文规范键 `North/South/East/West`。详见 5.6.5。
- `!!pc list` 一门炮一条消息，防止炮多时单条 `tellraw` 过长被客户端截断。
- `!!pc info` 按 ROM 状态分支：强加载旧 `RomLayout` 保留旧参数、挡位表、旧方向位映射（渲染文案仍为“打角器”，映射值如 `10→East` 为英文全称）；
  有显式 `weak_rom` 的弱加载展示上/下层、来源 `显式 weak_rom`、逐段柱序权重、方向表、容量；方向表四方向真值 `North/South/East/West` 与对应红蓝位、四位码均为英文；未标定弱加载展示未配置状态与原因。
  各分支都保留位置、初速、默认角、偏差上限、版本、来源文件、备注等通用信息；默认角直接显示英文四角全称（如 `NorthEast`/`NorthWest`），不显示汉字方位。`list`/生成失败提示见 5.6.5。

**`RTextList.set_hover_text` 的坑**：它只作用在 `RTextList` 的空 header 上，不会覆盖整行。
要么把 hover 设在某个具体子 `RText` 上（本项目做法），要么每个子元素都设。

### 7.6 权限

- `config.permission`（默认 0）控制整个 `!!pc` 树，`requires(allowed)` 包在根节点上。
- `config.admin_permission`（默认 3）只控制 `reload`，在 `Literal('reload').requires(...)` 上。
- 调整权限后需 `!!MCDR reload plugin`（`allowed` 闭包读模块级 `config`，reload plugin 才刷新）。

### 7.7 踩过的坑（改代码前先看）

1. **`CommandSource.get_server()` 不是 `PluginServerInterface`。** 它返回只读的
   `ServerInterface`，没有 `get_data_folder()`、`logger`、`load_config_simple`。
   凡是要用这些能力的地方，只能用 `on_load` 存下来的 `_server`。
   1.0.1 的 `!!pc reload` 崩溃就是这个：`AttributeError: 'ServerInterface' object has no attribute 'get_data_folder'`。
2. **`AbstractNode.then()` 返回 self，不是 child。** 写 `Literal('a').then(X).then(Y)` 是把
   X、Y 都挂在 `a` 下。测试桩一开始按"返回 child"实现，导致命令树只剩下最后一个分支。
3. **`.runs(func)` 的 arity 是 MCDR 按函数签名判断的**：1 参只给 `source`，2 参给
   `(source, context)`。本地桩要模拟这一点，否则测试里会出现"参数多了一个"。
4. **`RColor` 成员全小写**；`Serializable` 字段必须有默认值。
5. MCDR 2.15 的元数据文件名是 `mcdreforged.plugin.json`，不是 `mcdr.plugin.json`。
   `name` 只能是字符串（2.15.7 的 `metadata.py` 第 107 行 `check_type(self.name, str)`），写成语言字典会让插件
   在加载阶段直接失败：`TypeError: Except type <class 'str'>, but found type <class 'dict'>`。
   `description` 才支持 `str` 或语言字典（如 `{"zh_cn": "...", "en_us": "..."}`）。
6. 打包结构必须是 zip 根目录放 `mcdreforged.plugin.json` + 包目录（`pearl_calculator_mcdr/`），
   包名必须和插件 id 一致（默认 entrypoint）。

---

## 8. 与上游、网页版的差异及已知限制

**本次离线实算对照（2026-12-26，真实只读实测；完整表、镜像哈希与限制见 [README 5.1 与离线 RS 构建的实算对照](../README.md#51-与离线-rs-构建的实算对照2026-12-26)）**

- 对照对象是用户提供的早期离线镜像 `PearlCalculatorRS-offline`（`pcrs.lolicon.best` 旧构建，不是从当前 Rust 源码重编）。**原件未改动**：只读复制三个 assets 到临时目录，仅把胶水 JS 里的 WASM 加载地址改为 base64 data URL，在 Node 下调用旧 WASM。旧 WASM 与插件同用 `Post1212`、同一份原始配置和世界坐标目标。
- y 截面目标 `(1000,128,-1000)` 的首方案：

| 炮与原始配置 | 旧离线 WASM | 本插件（1.3.2 时采集；1.3.3 未改解算） |
| --- | --- | --- |
| 360FTL-ELEVATE，`tests/fixtures/360FTL-ELEVATE.json` | East，蓝 2 / 红 29 / 合计 31；tick 582，偏差 30.025142 格 | East，蓝 2 / 红 29 / 合计 31；tick 583，偏差 30.189559 格 |
| Lavandula-320FTL，`tests/fixtures/Lavandula-320FTL.json` | East，蓝 28 / 红 18 / 合计 46；tick 475，偏差 39.687879 格 | East，蓝 28 / 红 18 / 合计 46；tick 476，偏差 39.834961 格 |

- 两门炮均为 1 条方案，方向、蓝/红数量与合计一致；偏差分别相差 `0.1644` / `0.1471` 格，旧构建各少 1 tick。旧接口落点仍在 y 截面上方约 1.26 格，属于停点/命中 tick 的口径差异，不宣称固定 1~3 格偏差，也不把任何一方当作逐位 oracle。
- 两坐标地面模式不能与插件直接混比：旧 WASM 在 360 / Lavandula 的 `(1000,-1000)` 上分别返回 **1556 / 1791** 条候选，首条是 tick=1、珍珠仍在炮口上空约 267 格时的近掠解，并非“只回少量”；本插件保留 `min_descent=5`，各返回 1 条（tick=541 / 3725）。

1. **Magnolia 偏差数字（1.3.0 之前旧稿的历史记录，不可泛化）**：旧稿记录 `pcrs.lolicon.best` 的离线镜像是一份较早的 WASM 构建；同一目标（Magnolia, `(1000,128,−1000)`）它报偏差 `33.616` / `39.318`，当时的本插件算出来 `35.491` / `41.845`，两边给出的方案相同（East/North × 蓝 21/20、红 0）。这只是旧稿的 Magnolia 历史记录；本次 2026-12-26 离线对照没有完整配对旧版 Magnolia，不能把其中的差值或“1~3 格”当作固定偏差或可泛化结论。
2. **地面模式候选集（1.3.0 之前旧稿的 Magnolia 历史记录，不可泛化；本次对照已更正）**：旧稿曾记 Magnolia 地面模式网页旧构建只给 4 条且按距离由近到远、本插件 112 条。该记录只属于旧稿的 Magnolia，不能推出旧接口在别处“只回少量”；本次离线对照在 360 / Lavandula 两坐标目标上实测旧 WASM 各返回 1556 / 1791 条早 tick 近掠解，本插件按 `min_descent=5` 各返回 1 条，两者口径不同，不应直接比较条数或偏差（见上）。实战仍建议用带 y 的三坐标截面模式。
3. **`min_descent` 为插件自加**（见 4.4）：上游没有这一条，只影响本插件的两坐标地面模式；带 y 的截面对照不涉及它。
4. **三维矢量炮（竖组）暂不支持**：`calc_core` 保留了移植自上游的 `_solve_3d` 和 `generate_candidates` 的
   ±1 竖组扩展，`calculate_tnt_amount` 也接受 `cannon.vertical_tnt` 与 `cannon.max_vertical_tnt`，但：
   - `rom.py` 没有竖组段；强加载炮与弱加载炮带竖组都在 ROM 生成入口明确报错（`build` 开头 `if vertical: raise CannonError("竖组 TNT（三维矢量炮）暂不支持编码到 ROM")`，不会把两阶段逻辑用于竖组，也不会少拼几位）；
   - `cannon_data.py` 只从计算器配置的 `VerticalTNT` 读 `vertical_tnt`、从炮定义读 `max_vertical_tnt`（`data.get("max_vertical_tnt")`，不自动读配置里的 `MaxVerticalTNT`）；示例配置里没有竖组字段，属于未验证路径。`generate_candidates` 的 `max_tnt > 0` 两色过滤还要求 `not has_vertical`，竖组数量只在 `max_vertical_tnt is not None` 时单独限制（详见 4.3）。
   结论：**三维矢量炮暂不支持，不要对外宣称支持三维炮**；强加载旧 `rom` 与弱加载 `weak_rom` 都不能生成竖组 ROM。
5. **Legacy（≤1.20.4）用 f64 近似**，原版是 f32 逐 tick 累加；极小差异可能改变边界
   候选的排序。`Post1205` 无此问题（都是 f64）。
6. **无世界碰撞体**：上游接受 `world_collisions: &[AABBBox]`，本实现按空处理（原版网页
   也未使用）。所以珍珠不会被方块挡、不会落地。
7. **弱加载炮（Accumulation）解算自 1.3.0 起支持，物理仍对齐上游自由飞行**：不再固定 `Standard`。`generate_candidates`
   保留 `max_tnt` 过滤与竖组特判；`calculate_tnt_amount` 对 Accumulation 在未显式传 `max_tnt` 时把上限设 0，
   与上游唯一的模式分叉（Accumulation 不按 `MaxTNT` 过滤红蓝）对应；显式上限、强加载炮（Standard）与竖组限制不变。
   上游本身没有逐 tick 弱加载/复制物理，本插件也未新造这样的物理模型；`Offset` 归一、倍率两阶段见 5.6。**上游 Accumulation 仅跳过 `MaxTNT` 过滤并有两阶段 UI 展示，无实物逐 tick 物理；本插件实物 `weak_rom` 是显式标定。**
8. **ROM 位数**：Magnolia 示例为 **24 位**（蓝 11 + 两位方向位/旧 `angle` 2 + 红 11），与
   `examples/Magnolia-640FTL.cannon.json` 三个列表的长度一致。早期描述里出现过的
   "23 位" 已确认是笔误。强加载炮位串总长由 `rom.layout` 及列表决定；弱加载炮（显式 `weak_rom`）总位数为 `2 × columns 长度`
   （360 示例为 23 柱 × 上红下蓝 = 46 位）。两者不要互相当作长度约定。
9. **弱加载实物 ROM 只依赖显式标定，不等于上游计算模板**：1.3.1 起插件代码不内置任何具体炮的实物标定；1.3.0 初版的内置 360 标定已移除，360 仅作为 `examples/360FTL-ELEVATE.cannon.json` + `examples/360FTL-ELEVATE.json` 的显式可复制示例，不会自动套用。
   Accumulation（含只有旧模板或无模板的配置）可以算弹道，但要生成 ROM 必须在炮定义显式写 `weak_rom`（见 5.6.2）。
   四方向表逐炮查表，只支持四个基本方向，不能由 `DirectionMasks` 推实物四位；柱序/方向/层序和倍率来自显式标定与蓝图告示牌证据；用户已报告将 1.3.3 放到服务端测试没有出错，但未提供逐柱接线/打靶验收清单，不能据此宣布所有炮的实物标定均已验收。本次离线对照的已验证结论与限制见上及 [README 5.1](../README.md#51-与离线-rs-构建的实算对照2026-12-26)：两门弱加载炮的 y 截面首方案（方向、蓝/红数与合计）与旧 WASM 一致，旧构建少报 1 tick、偏差差约 0.15 格；旧接口只返回抽象模板激活索引与一对方向位，不产出 23 柱 46 位实物层序位串。

---

## 9. 测试与发布

### 9.1 测试桩（`tests/stub/mcdreforged/api/all.py`）

目的：不启动 MCDR 也能跑完整命令链路。包含：

- `RColor/RAction/RText/RTextList`：可拼接、可挂 click/hover，`to_plain_text()` 返回纯文本。
- 命令节点 `Literal/Text/GreedyText/Integer/Float`：`then()` 返回 self（与真实 MCDR 一致）、
  `runs()` 按签名记录 arity、`requires()` 存谓词。
- `walk()`：简单的 DFS 解析器，支持 GreedyText 吃剩余 token（多个 token 用空格拼接，不带尾随空白）。
- 严格 `Text` 桩（1.3.2 遗留，见 `tests/stub/mcdreforged/api/all.py:152-161`）：`_match` 对 kind 为 `text` 的 token 若含任意码点大于 127 的字符就返回不匹配，保留为比真实 MCDR 更严的节点类型防线；它不是真实 MCDR 2.15.7 的普遍行为（1.3.2 开发时本机真实 `Text` 能解析中文方向），1.3.3 不再把它当作线上根因的证据，也不据此宣称“修复中文”。1.3.3 的回归仍断言命令树中 `name=='direction'` 的唯一节点是 `GreedyText`，但所有到达功能层的命令统一传英文全称 `East` 等，不再靠宽松桩收中文；方向规则由 `cmd_rom` 的纯英文校验覆盖。
- `Serializable`、`new_thread`（直接调用）、`CommandSource`、`PluginServerInterface` 占位。
- 真实 MCDR 2.15.7 解析探针（1.3.2 开发时一次性验证，临时装包与脚本不进仓库）：从 `src` 导入插件并注册新命令树，`root._entry_execute` 对 `!!pc rom mag 1111 1111 东/西/北/south/west` 均得到 `context`（炮 `mag`、红蓝各 1111、方向为对应中文或小写英文）并返回已调度回调。探针只说明当时真实解析器能把这些参数交到回调上下文，不能解释线上客户端式红字与插件拒绝并存，根因仍未最终定位；1.3.3 的 `cmd_rom` 对汉字方向一律回红字拒绝，`south`/`west` 等英文全称大小写则归一到规范英文。完整回调输出由本地回归断言，不是游戏内实测。

`FakeServer`（`tests/test_plugin.py`）：内存里的 `register_command`、`load_config_simple`、
`get_data_folder`、`logger`、`run(line, source)`。
`FakeSource`：`reply` 收集文本；`get_server()` **故意返回只有 `is_server_running()` 的空壳**，
模拟真实 MCDR 的只读 `ServerInterface`——这是 1.0.1 那个 bug 的回归防线。

### 9.2 用例清单（`python tests/test_plugin.py`）

| # | 覆盖 |
| --- | --- |
| 1 | 加载：1 门炮、ROM 24 位、珍珠坐标 −18/−6 |
| 2 | y 截面解算：4 条，第一条 East/蓝21/红0 |
| 3 | pick：蓝位串 `01000100000`、角 `10`、总 24 位、分解 `21 = 20+1` |
| 4 | 手动 `!!pc rom` 使用显式 `East`，与 pick 一致；缺方向时先回红字提示且不生成位串 |
| 5 | 地面模式有结果 |
| 6 | 错误输入：坐标个数、炮不存在、挡位凑不出 |
| 7 | list / info 文本包含关键字 |
| 8 | 权限：低权限不能 reload；高权限能 reload 且不依赖 `get_server()` |
| 9 | `decompose` 边界：21→20+1、6 在 [4,3] 无解、7=4+3、0→空 |
| 10 | 元数据 id/版本一致、`name` 为字符串、`description` 类型合法；1.0 旧目录自动迁移且旧文件保留 |
| 11 | 内嵌 Bit 模板回归（样例 `tests/fixtures/test.json`）：纯配置直接加载为炮 `test`、自动推导 28 位、红蓝挡位顺序、`info` 来源提示、`rom` 输出分段位串；用可达目标 `20 114 -20` 跑 `calc` + `pick` 端到端也输出 28 位；包装省略 rom 回退且不重复加载、显式 rom 优先、swap=true 时 red/angle/blue 与逆序、缺字段/长度不符/缺方向映射/非布尔报错、无模板纯配置明确提示且省略 rom 的包装只报包装错 |
| 12 | 弱加载炮、帮助页与显式 `weak_rom`（`tests/test_weak_load.py`，由 main 延迟导入；弱加载/帮助页/方向解析共 235 项，与旧 54 项合计 289 PASS）：`!!pc`/`!!pc help` 一条消息 9 行、简介与每条说明同行；原始 360 纯配置仅计算（`rom=None`、`info` 不出现“内置”来源、list/rom/calc 行为）、原始 Lavandula 仅计算（East 蓝28 红18）、Offset 归一；显式示例两文件加载且来源 `显式 weak_rom`、`note` 作者 Sea_Of_StarS丶与视频、23 柱 46 位/方向表/容量；两阶段权重与重复 80 稳定取第 6 柱、红蓝独立倍率、348160/348500/99999/696320/696321/0 贡献闭合与错误；四方向真值、英文大小写与首尾空白、汉字/拼音/缩写等非英文全称拒绝、超容/负数/bool/未知方向/竖组拒绝、click 事件 46 位值、超容不输出；自拟交错/异层权重、`weak_rom` 与旧 `rom` 互斥（含空 `{}`）、Standard 拒绝 `weak_rom` 及全部非法校验；Accumulation 绕上限而显式上限仍有效、Standard 同配置仍截断、改倍率配置（360 改 640）不获标定与 Lavandula 仅计算但 calc 可用、pick/rom 明确报错、360 示例 calc+pick 端到端；强加载旧测试与模板/显式 rom 回归保持全绿 |
| 13 | 方向输入规则（1.3.3，`tests/test_weak_load.py`）：注册树中唯一的 `direction` 节点仍为 `GreedyText`，正常端到端命令统一传 `East`；`test_rom_direction_input` 验证 13 种有效输入（大小写变体，以及普通空格、Tab、全角空格在首尾的空白组合）去首尾空白后按 ASCII 不区分大小写归一为规范英文并生成位串；汉字、拼音、缩写、`NorthEast` 等报 `方向只能是 North / South / East / West（英文，不区分大小写）`，空串与纯空白报 `手动生成 ROM 必须写方向：North / South / East / West`，均为单条红字、不生成位串；`None` 不补位，强加载与弱加载省略方向都只回红字，不生成位串、不显示“打角器”；强加载显式 `East` 与 `North` 各自生成不同的 24 位串，输出无汉字方位；另装 `examples/Magnolia-640FTL.json` 与 `examples/Magnolia-640FTL.cannon.json` 验证强加载、弱加载示例互不串扰，`calc magnolia 1000 128 -1000` 的方案行显示 `East  蓝 21 红 0` 与 `North`，`pick` 输出全英文。旧强加载测试的两处手动 ROM 及超容用例改用显式 `East`，并新增缺方向先红字、不生成位串的断言 |

### 9.3 与旧 WASM 的离线实测对照（2026-12-26；临时脚本不入库）

**本次真实只读离线实测（非游戏内实测）**：对照对象是用户提供的早期离线镜像 `PearlCalculatorRS-offline`（`pcrs.lolicon.best` 旧构建，文件日期 2026-11-29，不是从当前 Rust 源码重编）。**原件未改动**：只读复制三个 assets 文件到临时目录，仅把胶水 JS 里的 WASM 加载地址改为 base64 data URL，在 Node v24.22.3 下调用旧 WASM。该旧 WASM **21 个导出可用**；插件侧调用当前源码 `calc_core.calculate_tnt_amount`，两边同用 `Post1212`、同一份原始配置与世界坐标目标。完整表、镜像哈希和限制见 [README 5.1](../README.md#51-与离线-rs-构建的实算对照2026-12-26)。

- **弹道 4 组配对**（360、Lavandula 各一组 y 截面 `(1000,128,-1000)` 与一组两坐标地面 `(1000,-1000)`）：y 截面两炮首方案的方向、蓝/红数与方案数完全一致，旧构建各少报 1 tick、偏差相差约 0.15 格（360：旧 tick 582 / 30.025142 vs 插件 tick 583 / 30.189559；Lavandula：旧 tick 475 / 39.687879 vs 插件 tick 476 / 39.834961），推测是停点/口径差异，不宣称固定 1~3 格，也不把任何一方当逐位 oracle。两坐标地面旧接口各返回 1556 / 1791 条（首条 tick=1 的近掠解），插件按 `min_descent=5` 各 1 条，不能直接混比。
- **360 的 TNT=99999 实物编码配对**：旧版确有倍率/标准位编码 API；`decode_with_multiplier([1,2,4,8,16,32,64,128,256],1360,99999)` 返回激活索引 `[6,3,0]`（对应倍率权重 `64,8,1`）与余数 `719`，再用标准模板解余数得 `680,20,10,4,3,2`。这与显式 360 示例的两阶段结果一致（插件红组贡献 `99999`）。但旧接口只返回抽象模板的激活索引和一对方向布尔值，**不返回上红下蓝的实物层序，也不产出 23 柱 46 位整串**；插件的实物 ROM 仍来自显式 `weak_rom`，不是把旧接口输出原样打印。
- **仅计算与模板缺失**：`Lavandula-320FTL.json` 原件缺 `SideMode`/`RedValues`/`MultiplierValues`，旧 WASM 的模板/编码函数报错；本插件按原始弱加载配置正常加载为仅计算（`rom=None`），弹道仍可算。360 原始配置的 `RedValues`/`MultiplierValues`/`Multiplier` 只用于旧计算器模板与本次对拍，不作为插件标定。
- **模式/上限是已识别差异**：旧 WASM 的弹道导出 ABI **不读 `Mode`**（同一输入额外传 `Accumulation`/`Bogus`/`Vector3D` 输出逐位相同），`maxTnt` 按单色 `max(red, blue)` 过滤候选；本插件对 `Mode=Accumulation` 默认不截断（等价旧接口传 `0` 或足够大上限），对 `Standard` 仍按 `max_tnt` 截断。两边共享自由飞行闭式弹道，不代表旧构建有逐 tick 弱加载物理；插件也不建模逐 tick 弱加载复制。
- **旧强加载历史对拍（仅作历史记录，不是本次实测）**：1.3.0 之前旧稿曾记 8 组随机目标的最优 `(红,蓝,方向)` 全一致、偏差数值有 1~3 格出入，并用 `calculate_raw_trace` 对拍第 1/2/3/100/126/127 tick 位置差在 1e-5 量级（f64 累加顺序）。本次未重跑这组 Magnolia/强加载旧对拍，也没有完整配对旧版 Magnolia；1~3 格不能作为固定偏差或本次弱加载的结论。

**限制**：本次只测了上述 4 组弹道配对与 360 的 99999 编码配对，未系统扫 Lavandula 的大数/近上限、其他坐标/高度/红蓝分布，未验证旧版 Magnolia 的完整配对，也未验证游戏内逐 tick 弱加载累积；不把旧构建或插件任一方当逐位 oracle；所有结果均为本地/离线计算，不是游戏内实测。临时对拍脚本与输出只在开发机临时目录，不入仓库，插件运行不依赖 Node/WASM。

**回归**：1.3.3 本地 `tests/test_plugin.py` 在 Python 3.15 下实跑 **289 PASS / 0 FAIL**（旧强加载/模板等 54 项 + 弱加载/帮助页/方向规则与解析 235 项）；这是本地回归结果，不是游戏内实测。用户随后将正式打包的 1.3.3 放到服务端测试，并反馈没有出错；该反馈仅覆盖用户实际测试的用法。

### 9.4 打包与版本约定

- `python build.py`：zip 内只含 `mcdreforged.plugin.json` 与 `pearl_calculator_mcdr/*.py`
  （跳过 `.pyc`），输出 `dist/pearl_calculator_mcdr-<version>.mcdr`。
- 版本号同时写在 `src/mcdreforged.plugin.json` 和 `src/pearl_calculator_mcdr/__init__.py` 的 `PLUGIN_VERSION`，两者均为 1.3.3；本手册对应 1.3.3，测试第 10 项校验两者一致。
- 每次改动都升版本号并写 `CHANGELOG.md`；`dist/` 在 `.gitignore` 里，release 时附产物。1.3.1 与 1.3.2 是开发期间区分构建的本地交付修订号；1.3.3 经用户服务端实测反馈无出错后，作为 `v1.3.3` 提交、打 tag 并用 GitHub Release 附件发布。1.3.2 的输入节点与“修复中文方向”结论只是该版的历史记录，已被 1.3.3 纠正（见 7.2）。
- 交付前：`python tests/test_plugin.py` 全绿 → `python build.py`。1.3.3 本轮在 Python 3.15 下本地实跑 `tests/test_plugin.py`：289 PASS / 0 FAIL、退出码 0；本地包 `dist/pearl_calculator_mcdr-1.3.3.mcdr`（32140 字节）的 SHA-256 为 `bd5524f3b86ee43e8a60747f13a2aaf14e72f5f707bb65fad096171302e5b596`。以上是本地回归与打包结果。用户随后实际把该包放到服务端测试并反馈没有出错；该结果作为 1.3.3 的实测反馈记录，不扩大为对全部配置和电路的验收。

---

## 10. 扩展指南

### 加一门炮（不改代码）

1. 计算器里导出配置 → 放到 `config/pearl_calculator_mcdr/cannons/XXX.json`（建议纯 ASCII 无空格文件名作指令别名）。
2. 强加载炮（Standard）且配置带内嵌 Bit 模板、实物是有序对称 ROM：直接 `!!pc reload`，炮名取文件名（去扩展名），跳到第 5 步。
3. 弱加载炮（`Mode=Accumulation`）：先直接加载，可算弹道；`list/info` 会显示仅计算，`rom=None`。插件代码不内置任何炮的实物标定；`examples/360` 只是不会自动套用的显式示例，纯配置（包括原始 360 配置）不会自动有实物 ROM。
   要出实物 ROM，必须另写炮定义：复制 `examples/360FTL-ELEVATE.cannon.json` 为 `XXX.cannon.json`，并把原始配置（可参考 `examples/360FTL-ELEVATE.json`）同目录放置，保持 `calculator` 指向它；按实物告示牌或逐柱实测核对后修改 `upper/lower`、有序 `columns`（角色/各色权重/方向列 label）、`factor`、`directions`。
   示例里的 23 柱数值只对应 360 的标定，不能只改名字套到别的炮上；程序也不会拿模板数值去匹配示例或任何内置表。
4. 强加载炮其他情况复制 `examples/Magnolia-640FTL.cannon.json` 改成 `XXX.cannon.json`，改
   `name/aliases/calculator/pearl_x/pearl_z/rom.*`（强加载炮 Standard 也可省略 `rom` 让带内嵌 Bit 模板的配置自动推导）。
5. `!!pc reload` → `!!pc info XXX` 核对模式/位数/挡位表/ROM 来源 → `!!pc calc XXX <目标>` 在服务器实测。

### 加一门不同排布的炮

强加载旧 `RomLayout` 只改 `rom.layout` 与三个列表，例如 `["blue","red","angle"]`；当前**不支持逐柱交错**
（只能整段，红蓝共用同一权重模板）。弱加载 `WeakLoadRom.columns` 原生是逐柱有序表，支持任意三类角色交错、
上下层不同权重，以及红蓝各一套方向位列（列数由 `direction` 列数决定，360 为每色两位）；新弱加载炮用它，不必改旧 DP/RomLayout。若要强加载炮也支持交错，则需重构
`RomLayout.layout` 与 `build()` 拼装约 30 行，接口不变，但这不是本轮已实现内容。

### 加一种珍珠物理版本

1. `calc_core` 里给版本加常量，在 `Trajectory._horiz/_vert`、`solve_theoretical_tnt`
   的 `if version == ...` 分支补公式，在 `cannon_data.Cannon` 的 `version` 白名单加一项。
2. 用新版本的 `calculate_raw_trace` 对拍前几个 tick。
3. `README` 的 `version` 字段表加一行。

### 让 `calc_core` 支持竖组 ROM

以下是强加载旧 DP 路径的扩展示意；弱加载 `WeakLoadRom` 目前只建模两色上下层，若还要支持竖组需另行设计第三组权重/柱位/方向表，不能用旧布局补丁冒充。

1. `rom.py` 加 `vertical_values` 与 layout 段名 `vertical`；`RomLayout.describe` 同步。
2. `build()` 去掉 `vertical != 0` 的报错，按与红蓝相同的方式拆位拼段。
3. `cannon_data` 已有 `vertical_tnt` 读取，补上炮定义 `rom.vertical` 的校验和 README。
4. 在 `validate_candidates` 的 `TNTResult` 已带 `vertical`，渲染里已有 `竖` 字样，无需改。

### 加一条指令 / 改输出格式

指令在 `register_commands` 里挂节点即可；输出统一走 `RTextList`，可复用的辅助函数有
`_fmt_num`、`_render_results`、`_render_rom`；弱加载输出隔离在 `_render_weak_rom`。新增对外可见文案记得同步 README 的指令表和
测试（强加载旧流程回归在 `tests/test_plugin.py`，弱加载/帮助页在 `tests/test_weak_load.py`，文本子串断言；命令结构回归若增加指令需同时更新桩与权限测试）。

---

## 11. 排错速查

| 现象 | 最可能的原因 | 看哪里 |
| --- | --- | --- |
| `!!pc list` 没有炮 | 不是 `.json` / 强加载纯配置没有内嵌 Bit 模板且没有炮定义 / `enabled:false` / 配置不合法 | 控制台 `炮配置加载失败`；纯配置无模板提示看 6.1（弱加载纯配置即使无模板也可加载为仅计算） |
| 提示 `未加载——这是计算器配置，但没有可取用的内嵌 Bit 模板` | 强加载纯配置缺少 `SideMode/RedValues/DirectionMasks` | 换带模板的导出配置，或写带 `calculator` 与旧 `rom` 的炮定义（6.1、5.2）；弱加载纯配置不适用此失败 |
| `!!pc info` 显示「内嵌 Bit 模板（自动推导）」但位数/顺序不对 | 强加载炮物理布线与导出模板不一致，或并非红蓝两组有序对称 | 写显式旧 `rom` 覆盖（5.2）；弱加载不能靠旧推导，见下 |
| `list/info` 显示 `仅计算·未配置弱加载 ROM` / `ROM 状态  未配置` | 炮是 `Mode=Accumulation`，炮定义没有显式 `weak_rom`（插件代码不内置任何炮的标定；`examples/360` 显式示例不会自动套用，模板数值/文件名不参与匹配） | 仍可 `calc`；核对炮型，写显式 `weak_rom` 或参考 `examples/360FTL-ELEVATE.cannon.json`（5.6.2） |
| `生成 ROM 失败：这门弱加载炮没有配置实物 ROM 标定（weak_rom）...` | 对未标定弱加载炮执行 `pick`/`rom`，或旧会话持有旧状态 | 按上一条在炮定义补 `weak_rom`，`!!pc reload` 后重新 `calc` 再 `pick`；不要期待它套强加载旧模板或任何内置值 |
| `红组/蓝组 N 无法用 weak_rom 的两阶段挡位精确表示：...仍差 ...` | 目标超出该层两级容量，或 factor/权重不能补齐余数（如 360 示例的 696321） | 对照 `!!pc info` 的每色理论容量/factor、是否传错颜色 TNT；不要手改余数或静默省略（5.6.3） |
| 日志有 `weak_rom ...` 校验错误 | 显式布局结构/权重/factor/方向表非法，或与旧 `rom` 混写，或在强加载炮里写了 `weak_rom` | 对照 6.4 表与 `examples/360FTL-ELEVATE.cannon.json`，按实物逐柱填写；该炮文件未加载，其他炮不受影响 |
| 弱加载出串了，但层/柱序/方向与实物不符 | 显式 `weak_rom` 标定有误（插件没有内置表可覆盖） | 按实物核对并修正该炮的 `weak_rom`：上层红/下层蓝、从左到右各柱、四方向红蓝位；`!!pc reload` 后重新 `calc`/`rom`，并在服务器实测后修标定与回归（5.6.1/5.6.4） |
| `!!pc rom <炮> <红> <蓝>` 省略方向，或方向写成汉字、拼音、缩写时只回红字 | 1.3.3 起方向必填，只收 ASCII 英文全称（不区分大小写）；`None` 或去空白后为空 → `手动生成 ROM 必须写方向：North / South / East / West`；其余非法值 → `方向只能是 North / South / East / West（英文，不区分大小写）`；均直接 `return`，不生成、不补位、不按默认红蓝 TNT 角反推 | 显式写 `North/South/East/West` 之一重试；`calc`/`pick` 的方向来自解算结果，不需手填（7.2、7.5） |
| 提示 `找不到计算器配置` | `calculator` 文件名或路径错 | `cannons/` 目录 |
| `解算没有可行方案` | 目标超出射程、`max_distance` 太小、珍珠 x/z 填错 | `!!pc info` 的珍珠位置；放宽 `max_distance` |
| 结果整体偏移 | `pearl_x/pearl_z` 填反或没填 | 同上 |
| 偏差比网页大 1~3 格 | 已知版本差异，方案相同 | 第 8 节 |
| 地面模式结果特别多 | 无地形数据的固有现象 | 建议改用 y 截面 |
| `红组 N 用挡位...凑不出来` | 强加载炮旧 `rom.red/blue` 挡位表缺位（弱加载有独立两阶段报错，见上） | `!!pc info` 的挡位表 |
| 位串长度不对 | 强加载炮 `rom.layout` / 列表长度错；弱加载看显式 `columns` 柱数与 `upper/lower` | `!!pc info` 的总位数；360 示例应为 23 柱 46 位 |
| `竖组 TNT（三维矢量炮）暂不支持编码到 ROM` | 炮配置带 `VerticalTNT` 且解出了竖组解；强加载与弱加载的 ROM 生成都不支持竖组 | 第 8 节第 4/7/9 点；当前暂不支持三维矢量炮 |
| 重载后权限没变 | 权限读自 `config.json`，需 `!!MCDR reload plugin` | 第 7.6 节 |
| `AttributeError: 'ServerInterface' object has no attribute ...` | 在指令回调里用了 `src.get_server()` 的完整能力 | 第 7.7 节第 1 条 |

---

## 附录 A：上游文件映射

| 本仓库 | PearlCalculatorRS（`pearl_calculator_core`） |
| --- | --- |
| `calc_core.py` 常量区 | `physics/constants/constants.rs` |
| `Trajectory` | `physics/entities/movement.rs`（`PearlMovement` 各实现） |
| `tnt_motion` | `calculation/simulation.rs::calculate_tnt_motion` |
| `solve_theoretical_tnt` / `_solve_plane` / `_solve_3d` | `calculation/solver.rs` |
| `generate_candidates` | `calculation/optimizer.rs` |
| `_scan_hits` / `_plane_intersection` / `validate_candidates` | `calculation/simulation.rs::scan_internal/measure_hit` + `calculation/trace.rs::validate_candidates` |
| `resolve_vectors` | `calculation/vectors.rs::resolve_vectors_for_direction` |
| `directions_from_angle_with_fallbacks` | `physics/world/direction.rs` |
| `calculate_tnt_amount` | `calculation/calculation.rs` + `pearl_calculator_bridge/src/api.rs` |

## 附录 B：本次移植有意的偏离（汇总）

| 项 | 上游 | 本实现 | 理由 |
| --- | --- | --- | --- |
| 候选验证的位置计算 | 逐 tick 累加 | 闭式解 O(1) | Python 性能 |
| 地面模式 | 仅 `dist ≤ max_distance` | 加 `min_descent=5` 限制 + 修复后的横截面判定 | 去掉"未下降就掠过"的荒谬解 |
| 竖组 ROM | 无 | 明确报错 | 不做半成品 |
| Legacy | f32 | f64 | 简化，已注明近似 |
| 世界碰撞 | 支持 AABB | 空 | 与网页版一致，无数据来源 |
| Accumulation 模式（解算） | 支持，但不按 `MaxTNT` 过滤红蓝 | 同样自由飞行闭式；默认上限设 0 复现此分叉，竖组仍单独限制/ROM 拒绝；显式上限保留 | 对齐上游唯一模式分支，保留强加载与高级显式限制 |
| 弱加载实物 ROM / 四位方向 | 无此实现；仅倍率模板两阶段与一对方向位，`DirectionMasks` 非实物 | 新增 `WeakLoadRom`/两阶段稳定贪心/分层物理柱序；只从显式 `weak_rom` 构造，插件代码不内置任何具体炮的标定；`examples/360FTL-ELEVATE.cannon.json` 是显式可复制示例，不会自动套用，未标定仅计算 | 游戏内可照摆需要真实接线标定，不能把计算模板或 UI 交换主题冒充实物；1.3.3 用户报告服务端测试无出错，但未逐柱验收电路；离线 WASM 对照与本地回归仍不能替代实机电气验证 |
| 弱加载标定来源（1.3.1 起） | 上游无实物标定；1.3.0 曾内置 360 | 1.3.1 起已移除内置标定：插件代码不内置，只认炮定义显式 `weak_rom`；`examples/360` 不会自动套用，原始配置与模板不再触发任何标定 | 一台炮的告示牌不能当所有炮的绝对真理；标定归用户显式配置、随示例分发、由实物核对 |

## 附录 C：文件与阅读顺序建议

1. `src/pearl_calculator_mcdr/__init__.py` —— 先看指令与渲染，知道产品长什么样
2. `cannon_data.py` —— 知道输入数据长什么样
3. `calc_core.py` —— 核心；先读 `calculate_tnt_amount` 顶层，再按 3→4 节顺序看函数
4. `rom.py` —— 最后是位串部分
5. `tests/test_plugin.py` —— 看强加载旧流程行为断言与总入口；`tests/test_weak_load.py` —— 看弱加载显式标定、两阶段边界、仅计算、帮助页及端到端用例

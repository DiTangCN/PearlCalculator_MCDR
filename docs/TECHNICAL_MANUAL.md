# PearlCalculator_MCDR 技术手册

> 面向：要改代码、排查算错、加功能的人。只讲**当前实现**，不是需求文档。
> 对应版本：1.2.0。代码量约 2.0k 行（插件约 1.7k + 测试约 0.6k），全部读完约 1 小时。

目录：[1 背景](#1-背景与术语) · [2 架构](#2-总体架构) · [3 物理模型](#3-物理模型精度与边界) ·
[4 求解算法](#4-求解算法) · [5 ROM 编码](#5-rom-编码) · [6 配置系统](#6-配置系统) ·
[7 MCDR 集成层](#7-mcdr-集成层) · [8 差异与限制](#8-与上游网页版的差异及已知限制) ·
[9 测试与发布](#9-测试与发布) · [10 扩展指南](#10-扩展指南) · [11 排错速查](#11-排错速查)

---

## 1. 背景与术语

珍珠炮（FTL pearl cannon）用大量 TNT 的爆炸冲量把末影珍珠加速到极高速度，把它打到一个
预设目标。一门炮能打到哪、打多准，取决于红组/蓝组各用了多少颗 TNT、以及打角器选哪个方向。
游戏内没法直接看出"该摆多少"，所以需要算。

| 术语 | 含义 |
| --- | --- |
| 珍珠炮 / 炮 | 一台机器。本插件里对应一份计算器配置 + 一份炮定义 |
| 红组 / 蓝组 | 两组 TNT 阵列。各自的总冲量向量方向不同，数量相加得到初速 |
| 打角器（duper） | 决定炮朝向的机构，4 个朝向用 2 位表示 |
| 打角器位 | 炮定义里的 `rom.angle`：`"00"→某方向`，每个炮映射不固定 |
| ROM | 炮上一串开关（0/1）。每一位对应一个 TNT 挡位或打角器的一根线。**顺序因炮而异** |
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
│   load_cannons()    扫描+校验       RomLayout.build()       │
│   Cannon          运行时对象        decompose() 挡位拆解      │
│   RomLayout       排布校验                        │        │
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
     XXX.json            计算器导出的配置（带内嵌 Bit 模板时可直接作为炮）
     XXX.cannon.json     可选的炮定义（显式 rom 优先；省略时回退内嵌模板）
```

### 模块职责

| 文件 | 行数 | 职责 | 依赖 MCDR？ |
| --- | --- | --- | --- |
| `calc_core.py` | ~676 | 弹道物理、求解、验证 | 否 |
| `cannon_data.py` | ~398 | 读配置、容错取值、校验、构造 `Cannon` / `RomLayout`，从内嵌 Bit 模板推导 ROM | 否 |
| `rom.py` | ~118 | 挡位拆解、拼位串、生成可渲染结构 | 否 |
| `__init__.py` | ~496 | MCDR 生命周期、指令、会话、渲染 | 是 |

依赖方向单向：`__init__ → {cannon_data, rom, calc_core}`，`cannon_data → calc_core.Vec3`，
`rom → cannon_data.CannonError`。`calc_core` 不反向依赖任何模块（除标准库 `math`、`typing`），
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
  → cmd_pick() → rom.build(cannon.rom, red, blue, direction) → _render_rom()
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

本项目的实测环境（MC 26.1.2）走 `Post1212`。`Legacy` 只做了 f64 近似（原版是 f32 累加），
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

以 Magnolia 为例（蓝默认 `SouthWest`，红默认 `NorthEast`）：打东（4）时 `4 & 10 = 0`，
蓝用西南角，红落到 `((~14)&15)|8 = 1|8 = 9 = 西北`；打北（1）时蓝仍用西南角，
红落到东南角。**结果里同一组红/蓝出现"东""北"两条且坐标相同**，就是因为这两个方向
最终选出的红/蓝角组合碰巧给出相同冲量。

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
- 同一 `(r,b)` 在不同方向下是两条独立结果（方向不同 → ROM 打角器位不同），都要保留。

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

地面模式慢是因为珍珠一直下坠，水平方向会在目标附近停留很多 tick，每个候选的有效 tick
列表很长；这是物理决定的，不是实现问题。

---

## 5. ROM 编码

### 5.1 数据模型

`RomLayout`（由炮定义的 `rom` 字段构造，或在省略 `rom` 时由 `from_bit_template()` 推导）：

| 属性 | 说明 |
| --- | --- |
| `layout` | 段顺序，例如 `["blue","angle","red"]`，段内连续，每段只能出现一次 |
| `blue_values` / `red_values` | 按**物理 ROM 顺序**排列的挡位值 |
| `angle` | `{"00": "West", "10": "East", ...}`，必须 4 组全给（如果 layout 含 angle） |
| `derived_from_bit_template` | 显式 `rom` 为 False；从计算器配置的内嵌 Bit 模板推导时为 True |

`total_bits` = 各段长度之和（angle 固定 2 位）。`describe()` 输出人类可读的
`蓝11位+角2位+红11位=24位`，`!!pc info` 和日志里用。
`derived_from_bit_template=True` 时，`!!pc info` 额外显示「ROM 来源  计算器配置内嵌 Bit 模板（自动推导）」。

### 5.2 从内嵌 Bit 模板推导（有序对称 ROM）

新版的 PearlCalculatorRS 计算器配置（导出配置 / 分享码）可能内嵌一套 Bit 模板：
`SideMode`（每侧槽位数）、`RedValues`（按界面顺序导出的挡位数组）、
`DirectionMasks`（两位打角器位串 → 方向）和可选的 `IsRedArrowCenter`。
它对应**红蓝两组各自有序、槽位关于中央打角器镜像对称（同一对称对挡位值相同）**的 ROM。

`RomLayout.from_bit_template(cfg)` 的读取与校验：

1. 完全没有模板字段（`SideMode` 缺失或为 0，且 `RedValues`、`DirectionMasks` 为空）→ 返回 `None`。
2. 只要出现部分模板字段，缺 `SideMode/RedValues/DirectionMasks` 任一 → 报
   `内嵌 Bit 模板不完整，缺少：…`，不猜。
3. `SideMode` 必须是正整数；`RedValues` 必须是长度等于 `SideMode` 的正整数数组，否则报错。
4. `DirectionMasks` 必须是对象，键恰好为 `00/01/10/11`，四个方向去重后恰好是
   `North/South/East/West`（也接受中文方向，构造时规范化）。
5. `IsRedArrowCenter` 缺省按 False；给了就必须是 JSON 布尔值。
6. 按上游 `build_export_config` / `BitInputSection` / `BitResultSection` 的语义推导：

| IsRedArrowCenter | layout（左→右） | 红组挡位（物理左→右） | 蓝组挡位（物理左→右） | angle |
| --- | --- | --- | --- | --- |
| false | blue, angle, red | `RedValues` 原顺序 | `reversed(RedValues)` | `DirectionMasks` 原样 |
| true（上游 is_swapped） | red, angle, blue | `reversed(RedValues)` | `RedValues` 原顺序 | `DirectionMasks` 原样 |

上游前端里 `topDisplay=V`、`botDisplay=reversed(V)`，导出时 `RedValues=reversed(V)`；
因此默认蓝组在左时，蓝组是 `RedValues` 的逆序，而红组保持 `RedValues` 原顺序。
两侧关于打角器镜像对称，所以靠近打角器的槽位在两组中取相同的最大值。

**样例 `test.json`**：`SideMode=13`、`RedValues=[640,320,120,100,60,40,20,10,5,4,3,2,1]`、
`IsRedArrowCenter=false`、`DirectionMasks={"10":"West","11":"South","00":"North","01":"East"}`，结果：

- layout = `["blue","angle","red"]`，总位数 13 + 2 + 13 = **28**
- `blue_values = [1,2,3,4,5,10,20,40,60,100,120,320,640]`
- `angle = {"10":"West","11":"South","00":"North","01":"East"}`
- `red_values = [640,320,120,100,60,40,20,10,5,4,3,2,1]`
- `!!pc rom test 0 1 东` 的分段位串为 `1000000000000 01 0000000000000`（`pick` 输出的分段串带空格；`flat` 为连续 28 位）

**边界**：推导只依赖导出格式，不能保证每门炮的物理布线都与之相符；
显式 `rom` 永远优先。ROM 无序、红蓝交错或打角器位置不同的炮必须显式写 `rom`。

### 5.3 挡位拆解

`decompose(count, values)` 是**子集和动态规划**：`dp[s] = (位数, 下标元组)`，
要求每个挡位至多用一次；目标是最少位数；位数相同时取字典序更小（更靠前）的下标元组。
返回下标列表（升序）；无解返回 `None`；`count = 0` 返回 `[]`。

为什么不用贪心：挡位集合不保证"大的一定能凑出来"。例如 `[4, 3]` 凑 6，贪心先拿 4 后
剩 2 失败；`values=[4,3,1]` 类的情形更常见。DP 的代价可忽略（挡位 11~16 个）。

`decomposition_text(count, values)` 把结果渲染成 `20+1`（按数值从大到小），给聊天栏看。

### 5.4 拼装

`build(rom, red, blue, direction, vertical=0)`：

1. `vertical != 0` → 抛 `CannonError`（没有竖组位定义，宁报错不静默错位）
2. 分别在红、蓝挡位表上 `decompose`；无解 → 抛 `CannonError`（消息带上数量和挡位表）
3. 按 `layout` 逐段生成 `(段名, 挡位值列表, 每位 0/1, 拼好的字符串)`；
   angle 段取 `rom.angle_bits_for(direction)` 的两个字符
4. 返回 `RomResult`：`sections`、`flat`（全串无分隔）、`grouped`（段间空格）

### 5.5 示例（Magnolia，方案 1）

```
蓝 21 → decompose → 20 + 1 → 下标 5,1
blue_values = [320, 1, 10, 640, 2, 20, 3, 4, 40, 80, 160]
bits        =  0   1  0   0   0  1  0  0  0  0  0
angle East  → "10"
red 0       → 全 0（11 位）
flat  = 01000100000 10 00000000000   (24 位)
```

---

## 6. 配置系统

### 6.1 目录布局

```
config/pearl_calculator_mcdr/
├── config.json                插件配置（MCDR 自动生成，带默认值）
└── cannons/                   可配置（config.cannon_dir）
    ├── test.json                       带内嵌 Bit 模板的纯计算器配置 → 直接加载为炮 test
    ├── Magnolia-640FTL.json            被炮定义引用的计算器配置 → 不重复加载
    └── Magnolia-640FTL.cannon.json     炮定义（含 "calculator" 字段和显式 rom）
```

`load_cannons(directory, defaults)` 是两遍扫描，单个文件出错只进 `errors`，不影响其他炮：

1. 第一遍读目录下全部 `.json`（按文件名排序），JSON 语法错误等直接收集；只保留顶层为对象的条目。
2. 再遍历条目，找出所有含字符串 `calculator` 的炮定义，用
   `os.path.normcase(os.path.abspath(os.path.join(os.path.dirname(path), target)))` 记入 `referenced`。
3. 第二遍按文件名加载：
   - 顶层含 `"calculator"`（即使不是字符串也按炮定义处理）→ `Cannon(path, data, defaults)`；
     省略 `rom`（或 `rom` 为空对象）时回退 `RomLayout.from_bit_template(cfg)`，推导失败抛明确的 `CannonError`。
   - 纯计算器配置且其绝对路径在 `referenced` 中 → `continue`，避免同一门炮重复加载。
   - 未被引用的纯配置 → 用 `RomLayout.from_bit_template(data)` 探测；返回 `None` 表示没有可用模板，
     在 `errors` 里记一条「未加载——这是计算器配置，但没有可取用的内嵌 Bit 模板…」并跳过（不再静默消失）。
     有模板则 `Cannon(path, {"calculator": fname}, defaults)`：炮名取文件名去扩展名，ROM 自动推导。
   - `enabled: false` 跳过；成功加载按 `cannon.name` 放入结果字典（重名时后者覆盖，这是既有行为）。
4. 注释：标准 JSON，不能写注释；`note` 字段可以当备注。

### 6.2 炮定义字段

见 README 的表。加载器额外行为：

- `name` 缺省用文件名（去扩展名）。
- `aliases` 逐个小写匹配；`matches()` 大小写不敏感。
- `enabled: false` 跳过该炮。
- `calculator` 可以是同目录文件名，也可以是内联对象。
- `rom` 可选：显式给出则完全以它为准（`derived_from_bit_template=False`）；省略时从配置内嵌 Bit 模板推导（见 5.2）。
- 直接加载的纯配置炮名取文件名；`pearl_x/pearl_z` 取配置里的 `Pearl.Position.x/z`（通常为 0）；
  `max_distance/max_ticks/version` 使用插件默认值（默认 50 格 / 10000 tick / Post1212），
  纯配置本身不能设置这些；要覆盖就写一个省略 `rom` 的炮定义指向它。
- `version` 只能是 `Legacy / Post1205 / Post1212`，否则报错。
- `max_tnt` 缺省取计算器配置的 `MaxTNT`（缺省 1280）。
- `max_distance / max_ticks / version` 缺省来自插件 `config.json` 的 `default_*`。

### 6.3 计算器配置的容错读取

计算器导出的键是 PascalCase（`Pearl`、`NorthWestTNT`、`DefaultRedTNTDirection`），
但经过分享码、网页面板或手抄后可能变成 camelCase / snake_case。
`_pick(d, *keys)` 先按候选名精确查，再统一去掉下划线和大小写后查，三种写法都能读。
需要读的键：`Pearl.Position/Motion`、四个 `*TNT`、`DefaultRed/BlueTNTDirection`、
`MaxTNT`、可选 `VerticalTNT`。

`_vec` 校验 X/Y/Z 都存在并转 float；任一缺失抛 `CannonError`。

### 6.4 校验清单（`CannonError` 消息）

| 触发 | 消息片段 |
| --- | --- |
| 非 JSON | `JSON 语法错误` |
| 缺 calculator / 文件不存在 | `缺少 calculator` / `找不到计算器配置` |
| 缺 Pearl / Position / Motion | `计算器配置缺少 Pearl` 等 |
| 缺四角 | `计算器配置缺少 NorthWestTNT` 等 |
| 默认方向非法 | `默认红组方向 非法：...` |
| rom 结构错 | `rom.layout 必须是非空数组` / `未知段` / `重复段` |
| layout 含 blue/red 但列表空 | `没给 rom.blue 挡位列表` |
| angle 不全或方向非法 | `rom.angle 必须给全...` / `方向非法` |
| 模板字段缺失 | `内嵌 Bit 模板不完整，缺少：...` |
| SideMode 非正整数 | `内嵌 Bit 模板的 SideMode 必须是正整数` |
| RedValues 非数组/长度不符/值非法 | `RedValues 必须是数组` / `SideMode=...与 RedValues...必须一致` / `RedValues[i] 必须是正整数` |
| DirectionMasks 非对象/缺项/方向重复或非法 | `DirectionMasks 必须是对象` / `必须恰好给全...` / `四个映射必须分别指向...` |
| IsRedArrowCenter 非布尔 | `IsRedArrowCenter 必须是 true/false` |
| 炮定义省略 rom 且配置无模板 | `炮定义省略了 rom，而计算器配置没有可用的内嵌 Bit 模板...` |
| 纯配置无模板（非报错而是跳过提示） | `未加载——这是计算器配置，但没有可取用的内嵌 Bit 模板...` |
| version 非法 | `version 只能是 Legacy/Post1205/Post1212` |

**单个文件坏掉不会影响其他炮**：`load_cannons` 捕获异常，收集到 `errors` 列表，
`reload_cannons` 逐条 `logger.warning`，`!!pc reload` 里也会 `reply` 给执行者。

### 6.5 热加载与旧目录迁移

- `!!pc reload`：重新读 `cannons/` 目录，替换模块级 `cannons` 字典；已打开的会话（`Session`）
  持有的是旧的 `Cannon` 对象，仍可继续 `pick`——不会引用到半新半旧的状态。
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
├── Literal('rom')  → Text('cannon') → Integer('red') → Integer('blue') [→ Text('direction')]
├── Literal('info') → Text('cannon')
└── Literal('reload').requires(admin_permission)
```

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
  解算本身 30ms 左右，地面模式最长 ~2s。
- `cmd_calc` 捕获异常、先 `reply` 中文错误再 `raise`：`reply` 让玩家知道失败，
  `raise` 让 MCDR 日志带上堆栈。
- 会话是进程内内存，重载插件/重启丢失。设计如此——解算便宜，重算即可。

### 7.5 聊天栏渲染

- 全部用 `RText / RTextList`，颜色只用 `RColor` 的小写枚举（`RColor.aqua` 等；
  大写成员会 `AttributeError`）。
- 方案列表每条一行，末尾 `[选择]` 设 `RAction.run_command` → `!!pc pick N`；
  悬停挂在 `t=xxx` 这一段上，显示落点世界坐标、yaw、pitch。
- ROM 输出：蓝组/红组各一段，先 `count = a+b` 的等式（`21 = 20+1`），再位串，
  括号里列挡位表；位串本身悬停显示"对应挡位"；`ROM` 那一行的 `grouped` 串带
  `RAction.suggest_command`，点一下把 `flat` 串放进聊天输入框。
- `!!pc list` 一门炮一条消息，防止炮多时单条 `tellraw` 过长被客户端截断。
- `!!pc info` 展示炮的全部关键参数（位置、初速、默认方向、ROM 排布、挡位表、打角器映射、
  版本、上限、来源文件、备注）。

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

1. **偏差数字 vs 离线网页版**：`pcrs.lolicon.best` 的离线镜像是一份较早的 WASM 构建。
   同一目标（Magnolia, (1000,128,−1000)），它报偏差 33.616 / 39.318，当前源码（本插件）
   算出来 35.491 / 41.845；但两边给出的**方案完全相同**（东/北 × 蓝 21/20、红 0）。
   已排除参数顺序问题，判定为版本差异；不打算去反向模拟旧构建。
2. **地面模式的候选集**：网页旧构建在地面模式只给很少的结果（实测 4 条），且按距离
   由近到远；本插件按"下降经过炮口以下 + 最小水平距离"给出更多解（实测 112 条）。
   两者都是"没有地形数据"下的近似，实战建议用 y 截面。
3. **`min_descent` 为插件自加**（见 4.4）：上游没有这一条。
4. **三维矢量炮（竖组）**：`calc_core` 移植了 `_solve_3d` 和 `generate_candidates` 的
   ±1 竖组扩展，`calculate_tnt_amount` 支持 `cannon.vertical_tnt`，但：
   - `rom.py` 没有竖组段（明确报错）；
   - `cannon_data.py` 虽会读 `VerticalTNT`，示例配置里没有，属于未验证路径。
   结论：**不要对外宣称支持三维炮**。
5. **Legacy（≤1.20.4）用 f64 近似**，原版是 f32 逐 tick 累加；极小差异可能改变边界
   候选的排序。`Post1205` 无此问题（都是 f64）。
6. **无世界碰撞体**：上游接受 `world_collisions: &[AABBBox]`，本实现按空处理（原版网页
   也未使用）。所以珍珠不会被方块挡、不会落地。
7. **未含 Accumulation 模式**：上游有 `CannonMode::Accumulation`（累加型炮），本插件固定
   `Standard`，`generate_candidates` 里也没有 Accumulation 的 `max_tnt` 特判。
8. **ROM 位数**：Magnolia 示例为 **24 位**（蓝 11 + 打角器 2 + 红 11），与
   `examples/Magnolia-640FTL.cannon.json` 三个列表的长度一致。早期描述里出现过的
   "23 位" 已确认是笔误。位串总长完全由配置数据决定，换炮只改列表，代码不感知位数。

---

## 9. 测试与发布

### 9.1 测试桩（`tests/stub/mcdreforged/api/all.py`）

目的：不启动 MCDR 也能跑完整命令链路。包含：

- `RColor/RAction/RText/RTextList`：可拼接、可挂 click/hover，`to_plain_text()` 返回纯文本。
- 命令节点 `Literal/Text/GreedyText/Integer/Float`：`then()` 返回 self（与真实 MCDR 一致）、
  `runs()` 按签名记录 arity、`requires()` 存谓词。
- `walk()`：简单的 DFS 解析器，支持 GreedyText 吃剩余 token。
- `Serializable`、`new_thread`（直接调用）、`CommandSource`、`PluginServerInterface` 占位。

`FakeServer`（`tests/test_plugin.py`）：内存里的 `register_command`、`load_config_simple`、
`get_data_folder`、`logger`、`run(line, source)`。
`FakeSource`：`reply` 收集文本；`get_server()` **故意返回只有 `is_server_running()` 的空壳**，
模拟真实 MCDR 的只读 `ServerInterface`——这是 1.0.1 那个 bug 的回归防线。

### 9.2 用例清单（`python tests/test_plugin.py`）

| # | 覆盖 |
| --- | --- |
| 1 | 加载：1 门炮、ROM 24 位、珍珠坐标 −18/−6 |
| 2 | y 截面解算：4 条，第一条 东/蓝21/红0 |
| 3 | pick：蓝位串 `01000100000`、角 `10`、总 24 位、分解 `21 = 20+1` |
| 4 | 手动 `!!pc rom` 与 pick 一致 |
| 5 | 地面模式有结果 |
| 6 | 错误输入：坐标个数、炮不存在、挡位凑不出 |
| 7 | list / info 文本包含关键字 |
| 8 | 权限：低权限不能 reload；高权限能 reload 且不依赖 `get_server()` |
| 9 | `decompose` 边界：21→20+1、6 在 [4,3] 无解、7=4+3、0→空 |
| 10 | 元数据 id/版本一致、`name` 为字符串、`description` 类型合法；1.0 旧目录自动迁移且旧文件保留 |
| 11 | 内嵌 Bit 模板回归（样例 `tests/fixtures/test.json`）：纯配置直接加载为炮 `test`、自动推导 28 位、红蓝挡位顺序、`info` 来源提示、`rom` 输出分段位串；用可达目标 `20 114 -20` 跑 `calc` + `pick` 端到端也输出 28 位；包装省略 rom 回退且不重复加载、显式 rom 优先、swap=true 时 red/angle/blue 与逆序、缺字段/长度不符/缺方向映射/非布尔报错、无模板纯配置明确提示且省略 rom 的包装只报包装错 |

### 9.3 与 WASM 对拍（开发期方法，仓库不含脚本）

离线网页的 WASM 胶水层重依赖 JS 对象，Node 直接 import 需要把
`assets/pearl_calculator_wasm_bg-*.js` 里的 wasm 路径从 `/assets/xxx.wasm` 改成
`data:application/wasm;base64,...`（Node 的 fetch 不认根路径）。改好后：

```js
import { calculate_tnt_amount } from './assets/pearl_calculator_wasm-D_E9KrzV.js';
const r = calculate_tnt_amount({ ...同上 input，Space3D 用 {x,y,z} 小写... });
```

对比结论（8 组随机目标）：**最优方案的 (红, 蓝, 方向) 全部一致**；偏差数值有 1~3 格出入
（原因见第 8 节）。另外用 `calculate_raw_trace` 对拍过第 1/2/3/100/126/127 tick 的位置，
差异在 1e-5 量级（f64 累加顺序）。

### 9.4 打包与版本约定

- `python build.py`：zip 内只含 `mcdreforged.plugin.json` 与 `pearl_calculator_mcdr/*.py`
  （跳过 `.pyc`），输出 `dist/pearl_calculator_mcdr-<version>.mcdr`。
- 版本号同时写在 `src/mcdreforged.plugin.json` 和 `__init__.PY:PLUGIN_VERSION`，
  测试第 10 项校验两者一致。
- 每次改动都升版本号并写 `CHANGELOG.md`；`dist/` 在 `.gitignore` 里，release 时附产物。
- 交付前：`python tests/test_plugin.py` 全绿 → `python build.py`。

---

## 10. 扩展指南

### 加一门炮（不改代码）

1. 计算器里导出配置 → 放到 `config/pearl_calculator_mcdr/cannons/XXX.json`
2. 若配置带内嵌 Bit 模板且你的炮是有序对称 ROM：直接 `!!pc reload`，炮名取文件名（去扩展名），跳到第 4 步。
3. 否则复制 `examples/Magnolia-640FTL.cannon.json` 改成 `XXX.cannon.json`，改
   `name/aliases/calculator/pearl_x/pearl_z/rom.*`（也可省略 `rom` 让带模板的配置自动推导）。
4. `!!pc info XXX` 核对位数、挡位表与 ROM 来源 → `!!pc calc XXX <目标>` 在服务器实测。

### 加一门不同排布的炮

只改 `rom.layout` 与三个列表即可，例如 `["blue","red","angle"]` 或红蓝交错（当前不支持
段内交错，只能整段）。如果需要交错排布，需把 `RomLayout.layout` 从"段名列表"改成
"每段位数的模板串"，并改 `build()` 的拼装循环——改动约 30 行，接口不变。

### 加一种珍珠物理版本

1. `calc_core` 里给版本加常量，在 `Trajectory._horiz/_vert`、`solve_theoretical_tnt`
   的 `if version == ...` 分支补公式，在 `cannon_data.Cannon` 的 `version` 白名单加一项。
2. 用新版本的 `calculate_raw_trace` 对拍前几个 tick。
3. `README` 的 `version` 字段表加一行。

### 让 `calc_core` 支持竖组 ROM

1. `rom.py` 加 `vertical_values` 与 layout 段名 `vertical`；`RomLayout.describe` 同步。
2. `build()` 去掉 `vertical != 0` 的报错，按与红蓝相同的方式拆位拼段。
3. `cannon_data` 已有 `vertical_tnt` 读取，补上炮定义 `rom.vertical` 的校验和 README。
4. 在 `validate_candidates` 的 `TNTResult` 已带 `vertical`，渲染里已有 `竖` 字样，无需改。

### 加一条指令 / 改输出格式

指令在 `register_commands` 里挂节点即可；输出统一走 `RTextList`，可复用的辅助函数有
`_fmt_num`、`_render_results`、`_render_rom`。新增对外可见文案记得同步 README 的指令表和
测试（`tests/test_plugin.py` 里用文本子串断言）。

---

## 11. 排错速查

| 现象 | 最可能的原因 | 看哪里 |
| --- | --- | --- |
| `!!pc list` 没有炮 | 不是 `.json` / 纯配置没有内嵌 Bit 模板且没有炮定义 / `enabled:false` / 配置不合法 | 控制台 `炮配置加载失败`；纯配置无模板提示看 6.1 |
| 提示 `未加载——这是计算器配置，但没有可取用的内嵌 Bit 模板` | 纯配置缺少 `SideMode/RedValues/DirectionMasks` | 换带模板的导出配置，或写带 `calculator` 与 `rom` 的炮定义（6.1、5.2） |
| `!!pc info` 显示「内嵌 Bit 模板（自动推导）」但位数/顺序不对 | 该炮物理布线与导出模板不一致，或配置并非红蓝两组有序对称 | 写显式 `rom` 覆盖（5.2） |
| 提示 `找不到计算器配置` | `calculator` 文件名或路径错 | `cannons/` 目录 |
| `解算没有可行方案` | 目标超出射程、`max_distance` 太小、珍珠 x/z 填错 | `!!pc info` 的珍珠位置；放宽 `max_distance` |
| 结果整体偏移 | `pearl_x/pearl_z` 填反或没填 | 同上 |
| 偏差比网页大 1~3 格 | 已知版本差异，方案相同 | 第 8 节 |
| 地面模式结果特别多 | 无地形数据的固有现象 | 建议改用 y 截面 |
| `红组 N 用挡位...凑不出来` | `rom.red/blue` 挡位表缺位 | `!!pc info` 的挡位表 |
| 位串长度不对 | `rom.layout` / 列表长度错 | `!!pc info` 的总位数 |
| `竖组 TNT 暂不支持...` | 炮配置带 `VerticalTNT` 且解出了竖组解 | 第 8 节第 4 点 |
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
| Accumulation 模式 | 支持 | 固定 Standard | 未在目标服务器使用 |

## 附录 C：文件与阅读顺序建议

1. `src/pearl_calculator_mcdr/__init__.py` —— 先看指令与渲染，知道产品长什么样
2. `cannon_data.py` —— 知道输入数据长什么样
3. `calc_core.py` —— 核心；先读 `calculate_tnt_amount` 顶层，再按 3→4 节顺序看函数
4. `rom.py` —— 最后是位串部分
5. `tests/test_plugin.py` —— 看行为断言

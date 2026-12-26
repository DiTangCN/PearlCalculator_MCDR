# PearlCalculator_MCDR

MCDReforged 珍珠炮解算插件：在服务器里用指令选炮、给目标坐标，插件按这门炮的
配置算弹道，列出几套可行的红/蓝 TNT 数量，选中一套后直接给出这门炮该拨的
**ROM 摆法位串**。

弹道计算是 [PearlCalculatorRS](https://github.com/addre98/PearlCalculatorRS)（MIT）
计算核心的纯 Python 移植，**不依赖浏览器 / Node / WASM**，Linux 服务器开箱即用。

- 环境：MCDR 2.15+ / Python 3.9+（在 MCDR 2.15.7 + Python 3.11.2 + MC 26.1.2 上实测）
- 指令前缀：`!!pc`
- 无第三方依赖，单文件 `.mcdr` 即装即用
- 文档：[技术手册](docs/TECHNICAL_MANUAL.md) · [同类项目调研](docs/PRIOR_ART.md)

---

## 1. 安装

1. 把 `dist/pearl_calculator_mcdr-1.1.1.mcdr` 丢进 MCDR 的 `plugins/`，`!!MCDR reload plugin`
2. 首次加载会自动建目录 `config/pearl_calculator_mcdr/cannons/`
3. 把炮配置丢进 `cannons/`（见下一节），执行 `!!pc reload`
4. `!!pc list` 能看到炮名就通了

> 目录不在默认位置时，改 `config/pearl_calculator_mcdr/config.json` 里的 `cannon_dir`。
>
> **从 1.0.x 升级**：插件 id 从 `pearl_cannon` 改为 `pearl_calculator_mcdr`，数据目录随之改名。
> 首次加载时如果新目录是空的、而 `config/pearl_cannon/cannons/` 里有文件，会自动复制一份
> 过来（旧目录保留，确认无误后可手动删）。

---

## 2. 炮配置怎么写

每门炮需要**两个文件**，都放在 `cannons/` 里：

| 文件 | 内容 | 从哪来 |
| --- | --- | --- |
| `XXX.json` | 计算器导出的配置（含四角 TNT 坐标、珍珠初速等） | 计算器「导出配置」，或 `carpet-ftlconfig` 采集 |
| `XXX.cannon.json` | 炮定义：指向上面那份，补珍珠 x/z 和 ROM 顺序（针对部分 ROM 无序的炮） | 手写，一次就好 |

插件只认带 `"calculator"` 字段的 JSON 作为炮定义，计算器配置本身会被自动跳过，
所以两类文件混在同一个目录里没关系。

### 炮定义字段

```json
{
  "name": "Magnolia-640FTL",
  "aliases": ["magnolia", "mag"],
  "calculator": "Magnolia-640FTL.json",
  "pearl_x": -18,
  "pearl_z": -6,
  "rom": {
    "layout": ["blue", "angle", "red"],
    "blue": [320, 1, 10, 640, 2, 20, 3, 4, 40, 80, 160],
    "red":  [160, 80, 40, 4, 3, 20, 2, 640, 10, 1, 320],
    "angle": {"00": "West", "10": "East", "01": "South", "11": "North"}
  },
  "max_distance": 50,
  "max_ticks": 10000,
  "version": "Post1212"
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `name` | 是 | 显示名，也是指令里用的名字（不分大小写） |
| `aliases` | 否 | 别名，方便手打 |
| `calculator` | 是 | 计算器配置文件名（同目录），或直接内联一份对象 |
| `pearl_x` / `pearl_z` | 建议 | 珍珠的 x/z 世界坐标。不填则用配置里的（通常是 0,0，会算错目标点） |
| `rom.layout` | 是 | 三段的先后顺序，见下 |
| `rom.blue` / `rom.red` | 是 | 挡位列表，**按这门炮 ROM 上开关的物理顺序写** |
| `rom.angle` | 是 | 打角器两位 → 方向，四组必须给全 |
| `max_distance` | 否 | 偏差上限（格），默认 50 |
| `max_ticks` | 否 | 最多模拟多少 tick，默认 10000 |
| `version` | 否 | 珍珠物理版本：`Legacy`(≤1.20.4) / `Post1205`(1.20.5~1.21.1) / `Post1212`(≥1.21.2)，默认 Post1212 |
| `max_tnt` | 否 | 单侧最大 TNT，默认取配置里的 `MaxTNT` |
| `max_vertical_tnt` | 否 | 竖组上限（当前仅 3D 求解用，普通炮不用填） |
| `note` | 否 | 备注，`!!pc info` 里会显示 |

### ROM 顺序（最容易填错的地方）

计算器只告诉你「红 N 蓝 M 朝东」，但**每门炮 ROM 的开关顺序是自己布线决定的**，
所以要按实际顺序把挡位列表写出来。插件按 `layout` 从左到右拼位串：

```
layout: ["blue", "angle", "red"]
→  蓝 11 位 + 打角器 2 位 + 红 11 位 = 24 位
```

`blue` 列表第 1 个数对应位串第 1 位，以此类推。
打角器固定占 2 位，`angle` 里的键就是那两位的字面值（`"10"` = 前 1 后 0）。

> **核对位数**：位串总长必须和你炮上 ROM 的开关数一致。
> `!!pc info <炮>` 会显示 `蓝11位+角2位+红11位=24位`（Magnolia 是 24 位）。
> 对不上说明某段的挡位数量或顺序填错了，改 `rom` 里的列表即可，不用动代码。

---

## 3. 玩家怎么用

| 指令 | 作用 |
| --- | --- |
| `!!pc calc <炮> <x> <z>` | 算地面落点（不拦截 y） |
| `!!pc calc <炮> <x> <y> <z>` | 算 y 截面拦截（推荐，和网页版勾选 y 截面一致） |
| `!!pc pick <序号>` | 选一条方案，输出 ROM 摆放 |
| `!!pc rom <炮> <红> <蓝> [方向]` | 已知数量时直接出 ROM |
| `!!pc list` | 看已加载的炮 |
| `!!pc info <炮>` | 看某门炮的坐标、ROM 排布、挡位表 |
| `!!pc reload` | 重载炮配置（需权限 3） |

坐标支持负数、逗号分隔；方向可写 `东/南/西/北` 或 `East/...`。

### 一次完整流程

```
> !!pc calc magnolia 1000 128 -1000
[珍珠炮] Magnolia-640FTL → (1000, 128, -1000)  [y=128 截面]
1. 东  蓝 21 红 0  偏差 35.49 格  t=127  [选择]
2. 北  蓝 21 红 0  偏差 35.49 格  t=127  [选择]
3. 东  蓝 20 红 0  偏差 41.85 格  t=127  [选择]
4. 北  蓝 20 红 0  偏差 41.85 格  t=127  [选择]
共 4 条方案，偏差由小到大。
耗时 0.03s

> （点 [选择]，等价于 !!pc pick 1）
[珍珠炮] Magnolia-640FTL  方案 1/4  东  蓝 21  红 0
蓝组 21 = 20+1
  01000100000   (320, 1, 10, 640, 2, 20, 3, 4, 40, 80, 160)
打角器 10 → 东   (10→东)
红组 0 = 0
  00000000000   (160, 80, 40, 4, 3, 20, 2, 640, 10, 1, 320)
ROM 01000100000 10 00000000000  (24 位)
```

- 位串下面括号里是「这位对应哪个挡位」，鼠标悬停在位串上也能看到
- 点 ROM 那一行会把整串塞进聊天框，方便复制
- 同一组红/蓝会同时出现「东」和「北」两条：这炮两个方向算出来落点相同，
  区别只在打角器那两位，随便挑一条即可

---

## 4. 出问题怎么查

| 症状 | 原因 | 处理 |
| --- | --- | --- |
| `!!pc list` 里没有炮 | 文件没被识别 | 确认是 `.json`、含 `"calculator"` 字段；看控制台 `炮配置加载失败：...` |
| 提示 `找不到计算器配置` | `calculator` 写的文件名不对 | 文件名要和 `cannons/` 里的实际文件名一致（含大小写） |
| `解算没有可行方案` | 目标太远/偏差上限太小 | 加大 `max_distance`，或先确认珍珠 x/z 填对了 |
| 结果明显不对（差几千格） | 珍珠 x/z 没填，或填反了 | `!!pc info <炮>` 看 `珍珠位置` |
| `红组 N 用挡位...凑不出来` | ROM 挡位表凑不出这个数 | 检查 `rom.red`/`rom.blue` 是否漏了挡位 |
| 位串长度和炮上开关数不符 | ROM 顺序/数量填错 | 按第 2 节核对，`!!pc info` 会显示总位数 |
| 提示 `没有这门炮` | 名字/别名不对 | `!!pc list` 看准确名字 |

日志里搜 `[pearl_calculator_mcdr]` 能看到加载详情和每次失败的配置文件。

---

## 5. 和网页版计算器的差异（重要）

1. **偏差数字可能差 1~3 格。** 离线版网页（`pcrs.lolicon.best` 的镜像）用的
   是一份较早的 WASM 构建，它在 y 截面模式下报的偏差和当前源码算出来的不完全一致。
   本插件按当前上游源码实现，**方案（红/蓝/方向）与网页版一致**，只有偏差数值有细微出入。
2. **地面模式（不给 y）的候选集更大。** 没有地形数据时，"落点"只能按
   「珍珠下降到炮口以下后，水平方向离目标最近的那一刻」来算。网页版旧构建会漏掉
   一部分更优解；本插件会列全，并按偏差排序。**实战建议直接用 y 截面模式**，
   它对应网页版勾选 y 截面，结果可直接对照。
3. **只支持常规 TNT 珍珠炮（Standard）**。三维矢量炮（VerticalTNT / Vector3D）
   的求解器没有移植——真要用，`rom` 里也没有竖组那几位的位置定义。

---

## 6. 同类项目

做之前查过 MCDR 生态，没有找到"目标坐标 → 解算 → 按炮出 ROM"一条龙的插件。
已有的是**单点工具**：

| 项目 | 形态 | 能力 | 与本站关系 |
| --- | --- | --- | --- |
| [PearlCannonHelper](https://github.com/SCT-Technology/PearlCannonHelper) | MCDR 插件（2020） | 给定红蓝 TNT 数，逐 tick 打印珍珠坐标 | 只做正向轨迹，无目标反解、无 ROM |
| [vector_pearl_cannon](https://github.com/CN-Tang/vector_pearl_cannon) | MCDR 插件（2025-11，MIT） | `!!ftl` 把红/蓝/方向转成 ROM 位串 | 挡位表写死为某服矢量炮，无轨迹、无多炮配置 |
| [PearlCalculatorRS](https://github.com/addre98/PearlCalculatorRS) | 桌面 / 网页计算器 | 完整的弹道求解 | 本插件算法的上游 |
| [astrbot_plugin_mc_admin](https://github.com/Xc-Star/astrbot_plugin_mc_admin) | AstrBot（QQ 机器人）插件 | 群内算珍珠炮落点 | 不是 MCDR，需自建机器人 |

完整的调研过程、对比和技术差异见 [docs/PRIOR_ART.md](docs/PRIOR_ART.md)。

---

## 7. 目录结构 / 开发

```
PearlCalculator_MCDR/
├── src/
│   ├── mcdreforged.plugin.json
│   └── pearl_calculator_mcdr/
│       ├── __init__.py      指令、会话、聊天栏渲染、热加载
│       ├── calc_core.py     弹道计算（不 import MCDR）
│       ├── cannon_data.py   炮配置加载与校验
│       └── rom.py           挡位拆解 + 位串生成
├── examples/                可直接抄的示例（Magnolia-640FTL）
├── tests/
│   ├── stub/                最小 MCDR API 替身，本地跑命令链路用
│   ├── test_plugin.py       端到端测试：加载 → 解算 → 选方案 → 出 ROM
│   └── try_calc.py          单独跑一次解算，看数值
├── docs/
│   ├── TECHNICAL_MANUAL.md  技术手册（原理、实现、扩展）
│   └── PRIOR_ART.md         同类项目调研
├── build.py                 打包成 dist/*.mcdr
├── CHANGELOG.md
├── LICENSE
└── README.md
```

改完代码跑一遍：

```bash
python tests/test_plugin.py     # 全部 PASS 再打包
python build.py                 # 生成 dist/pearl_calculator_mcdr-x.y.z.mcdr
```

`calc_core.py` 不 import MCDR，可以单独拿去做别的工具
（比如批量算落点、做网页版对照），示例见 `tests/try_calc.py`。
移植来源与许可见文件头注释与 `LICENSE`。

---

## 许可

MIT。弹道求解部分移植自 [PearlCalculatorRS](https://github.com/addre98/PearlCalculatorRS)
（Copyright (c) 2025 MliroLirrors Ingenuity，MIT），依据原许可保留其版权声明。

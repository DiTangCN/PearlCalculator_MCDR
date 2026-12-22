# 同类项目调研

> 调研时间：2026-12-22。MCDR 生态变化不快，但 GitHub 星数、仓库状态随时会变，引用时注明日期。

## 结论

**没有找到现成的"MCDR 插件：给目标坐标 → 自动解算 → 按炮输出 ROM 摆法"的完整实现。**

MCDR 生态里和珍珠炮沾边的只有两个小工具，各自只覆盖链条的一段：

- **[PearlCannonHelper](https://github.com/SCT-Technology/PearlCannonHelper)**（2020）：给红蓝 TNT 数，逐 tick 打印珍珠坐标——**正向轨迹**，不会反解目标，也不生成 ROM。
- **[vector_pearl_cannon](https://github.com/CN-Tang/vector_pearl_cannon)**（2025-11）：`!!ftl` 把红/蓝/方向转成 ROM 位串——**只做编码**，挡位表写死为某服的矢量炮，不读炮配置、不算弹道。

官方 [PluginCatalogue](https://github.com/MCDReforged/PluginCatalogue) 里没有任何珍珠炮相关插件（拉全量文件树按 `pearl / 珍珠 / cannon / ftl` 搜，只命中一个 `ender_pearl_tp`，是花珍珠传送的插件，无关）。

所以本项目的差异点很清楚：**多炮配置（每门炮一份计算器配置 + ROM 排布）+ 目标反解 + 选方案出 ROM**，在游戏内一条指令完成。既有工具一个都没把这几步串起来。

## 检索方法

| 途径 | 做法 | 结果 |
| --- | --- | --- |
| GitHub 仓库搜索 API | `pearl+mcdr`、`pearl+cannon+mcdr`、`珍珠炮+mcdr`、`珍珠炮+插件`、`cannon+mcdreforged`、`pearl+calculator+mcdreforged`、`ftl+pearl+mcdreforged` 等 | `pearl+mcdr` 4 个；`pearl+cannon+mcdr` 2 个；其余 0~1 个 |
| 网页搜索（中/英） | "MCDR 珍珠炮 插件"、"MCDReforged pearl cannon plugin" 等 | 命中上表两个 MCDR 插件，其余为网页计算器/百科 |
| 官方插件目录 | 拉 `PluginCatalogue` 全量 git tree（689 条、422 个文件）按关键词过滤 | 仅 `plugins/ender_pearl_tp`（无关） |
| 读源码确认 | 把候选仓库的插件源码拉下来看功能与命令 | 见下 |

搜索日期 2026-12-22。复现：`https://api.github.com/search/repositories?q=pearl+mcdr`。

## MCDR 插件（直接相关）

### PearlCannonHelper — SCT-Technology

- 仓库：https://github.com/SCT-Technology/PearlCannonHelper ｜ ★2 ｜ 创建/最后更新 2020-11-06 ｜ 无 License ｜ 单文件 79 行
- 命令：`!!pch 南模块tnt数 北模块tnt数 方向(s/w/e/n) 抛射or平射(p/h) 珍珠x 珍珠y 珍珠z 迭代次数`
- 实现：用 `on_info` 抓玩家聊天做指令解析（旧式写法），把几组写死的平均动量常数（如 `TNTX_h = 0.6025418158344771`）乘以 TNT 数得到初速，然后逐 tick 打印坐标。
- 局限：
  - 输入是 TNT 数量，**输出是坐标**；不能输入目标反解 TNT 数。
  - 动量常数写死，换一门炮/换版本就不准；只覆盖"南/北模块 + 方向 + 抛射/平射"这一种炮型。
  - 没有配置、没有 ROM、没有多炮概念；`server.say` 逐 tick 刷屏。
  - 2020 年后没再更新（早于 1.20.5 / 1.21.2 的珍珠物理改动）。
- 曾出现在 PluginCatalogue 的 PR #74，但官方目录当前未收录。

### vector_pearl_cannon — CN-Tang

- 仓库：https://github.com/CN-Tang/vector_pearl_cannon ｜ ★0 ｜ 创建/最后更新 2025-11-16 ｜ MIT ｜ 单文件 176 行
- 命令：`!!ftl <蓝TNT数> <east|north|south|west> <红TNT数>`
- 实现：`BLUE_WEIGHTS_ORIGINAL` / `RED_WEIGHTS_ORIGINAL` 两组 15 个写死的权重，按权重从大到小贪心拆位、再映射回原始顺序，输出按 3 位一组的位串 + 2 位方向码。
- 局限：
  - **挡位表是硬编码的**，只对 XTS 服务器那门矢量炮（15 蓝 + 2 方向 + 15 红 = 32 位）成立。
  - 输入是红蓝数量，不接目标坐标、不算轨迹。
  - 没有配置文件，换炮要改源码。
- 与本项目关系：唯一和本项目"ROM 输出"重叠的部分；本项目把挡位表、方向码映射、段顺序变成每门炮的配置数据，并补上前面的求解环节。

### 排除的搜索命中

- [Ender-Pearl-TP-MCDR](https://github.com/Mooling0602/Ender-Pearl-TP-MCDR)（★0）：花末影珍珠传送到玩家/坐标，只撞了"pearl"关键词，和珍珠炮无关。也是官方目录里唯一命中 `pearl` 的插件。
- [PearlRetentionStationBotHelper](https://github.com/xiaoshuaixia2012/PearlRetentionStationBotHelper)：配置珍珠滞留站假人，属于另一类设施，无关。

## 非 MCDR 的相关工具（算法/产品参考）

| 项目 | 形态 | 说明 |
| --- | --- | --- |
| [PearlCalculatorRS](https://github.com/addre98/PearlCalculatorRS) ｜ MIT | Tauri 桌面端 + WASM 网页 | 完整的珍珠炮计算器（常规/弱加载/三维矢量），支持配置导入导出、tick 轨迹、多解排序。**本项目的算法上游**。 |
| [PearlCalculatorCore](https://github.com/LegendsOfSky/PearlCalculatorCore) / PearlCalculatorCP | .NET Core + Avalonia 桌面端 | 更早一代计算器；RS 作者在 README 里注明核心思路参考自它。 |
| [MaintravWorld-PearlCannonCalculator](https://github.com/nightlight-hk/MaintravWorld-PearlCannonCalculator) | 网页 | 单个世界/单种炮的"坐标 ↔ 配置"换算表，非通用求解器。 |
| [astrbot_plugin_mc_admin](https://github.com/Xc-Star/astrbot_plugin_mc_admin) | AstrBot（QQ 机器人）插件 | 其中有 `zz` 珍珠炮落点计算，配置含珍珠炮配置、版本、红/蓝位权、方向编码；但运行在 QQ 机器人侧，不是 MCDR 插件。 |
| pearl.zxqblog.cn 等 | 网页 | 在线配置生成/解析工具，形态各异。 |

> 说明：`astrbot_plugin_mc_admin` 的细节来自其 README 检索摘要，未逐行读源码；如果要写对比文章建议再核对一次。

## 能力矩阵

| | 正向轨迹 | 目标反解 | 多炮配置 | ROM 编码 | 炮内指令 | 维护状态 |
| --- | --- | --- | --- | --- | --- | --- |
| PearlCannonHelper | ✅（写死动量） | ❌ | ❌ | ❌ | `!!pch` | 2020 停更 |
| vector_pearl_cannon | ❌ | ❌ | ❌（写死一套权重） | ✅（单炮） | `!!ftl` | 2025-11 一次性提交 |
| PearlCalculatorRS（非 MCDR） | ✅ | ✅ | ✅（配置文件） | ✅（bit 模板） | ❌ | 活跃 |
| **PearlCalculator_MCDR** | ✅ | ✅ | ✅（每炮两个 JSON） | ✅（按炮 ROM 排布） | `!!pc` | 本仓库 |

## 本项目的定位

1. **补上"目标坐标"这一端**：既有 MCDR 插件都停在"给数量算结果"或"给数量转码"；本项目是"给目标求解"。
2. **把炮当数据而不是代码**：计算器配置沿用 PearlCalculatorRS 导出格式，ROM 排布、珍珠 x/z、方向码用一份炮定义 JSON 描述；加炮不用改代码、不用重启。
3. **算法落在纯 Python 里**：不依赖 Node/WASM/浏览器，MCDR 跑在什么环境都能用。
4. **刻意不做的**：不做网页面板、不做 QQ 机器人、不内嵌求解器 UI。需要图形化就用 PearlCalculatorRS；本项目只解决"在服务器聊天栏里当场算一发"。

## 给后续维护者的提醒

- 这几个同类仓库星数都很低、多数停更，**不要把它们当作权威实现**；算法可信度以 PearlCalculatorRS 上游源码为准。
- 如果要在 README 或宣传里写"生态里没有同类"，建议写"截至 2026-12 未检索到"，并保留检索方法，方便别人复核。
- 新增能力前先看一眼 `PearlCalculatorRS` 是否已更新（尤其是新 MC 版本的珍珠物理），本项目 `calc_core.py` 依赖它的行为。

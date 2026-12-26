# 更新记录

版本号遵循语义化：`主版本.次版本.修订号`。每次交付都带版本号，`.mcdr` 文件名里能直接看出来。

## 1.2.0 — 2026-12-26

- 支持把带内嵌有序对称 ROM 的 PearlCalculatorRS 纯计算器配置（导出配置 / 分享码）直接放进 `cannons/`：
  配置内含 `SideMode`、`RedValues`、`DirectionMasks`（及可选的 `IsRedArrowCenter`）时，自动推导红蓝两组挡位顺序、
  打角器映射和位数并作为一门炮加载，炮名取文件名（去扩展名）；不用再额外写炮定义
- 炮定义省略 `rom` 时也回退到配置的内嵌 Bit 模板；显式 `rom` 永远优先，原有 Magnolia 示例行为不变
- 推导规则按上游导出格式：`IsRedArrowCenter=false` → `blue, angle, red`，蓝组为 `RedValues` 逆序、红组为原顺序；
  `true` → `red, angle, blue`，红组为逆序、蓝组为原顺序；`DirectionMasks` 原样作为打角器两位映射；
  总位数 = 两侧槽位数 × 2 + 2（`test.json` 为 13 + 2 + 13 = 28 位）
- 模板不完整或不合法时给出明确错误，不猜测；被炮定义引用的纯配置不再重复加载；
  没有模板的纯计算器配置不再静默跳过，而是提示需要补 `rom` 或使用带模板的配置
- `!!pc info` 对自动推导的炮额外显示 `ROM 来源  计算器配置内嵌 Bit 模板（自动推导）`
- 测试新增第 [11] 组：用 `tests/fixtures/test.json` 原始配置验证直接加载、28 位 ROM、info/rom、解算与 pick 端到端，
  以及包装省略 `rom` 回退、显式 `rom` 优先、swap=true、模板字段错误和无模板提示
- 文档更新：README 补充直接加载方式、模板推导规则与排错；技术手册同步配置系统、模型与测试清单

## 1.1.1 — 2026-12-26

- 修复 1.1.0 在 MCDR 2.15.7 上无法加载：`mcdreforged.plugin.json` 的 `name` 必须是字符串，
  不能写成语言字典，否则启动时报 `TypeError: Except type <class 'str'>, but found type <class 'dict'>`
  （2.15.7 的 `metadata.py` 第 107 行只校验 `name`；`description` 仍保留中英双语字典）
- `name` 定为 `PearlCalculator_MCDR`，与项目名一致
- 测试补元数据字段类型校验（`name` 为字符串；`description` 为字符串或「语言 → 字符串」字典）

## 1.1.0 — 2026-12-22

项目更名为 **PearlCalculator_MCDR**，准备公开到 GitHub。

- 插件 id / Python 包名由 `pearl_cannon` 改为 `pearl_calculator_mcdr`，
  数据目录相应变为 `config/pearl_calculator_mcdr/`
- 1.0.x 老服升级：首次加载时若新目录为空、旧目录 `config/pearl_cannon/cannons/` 有文件，
  自动复制过来（旧目录保留，不删）
- 插件元数据补中英双语名称/描述，作者改为 DiTang_CN
- 新增 `LICENSE`（MIT，含上游 PearlCalculatorRS 的版权声明）、`CHANGELOG.md`、`.gitignore`
- 新增 `docs/TECHNICAL_MANUAL.md`（技术手册）、`docs/PRIOR_ART.md`（同类项目调研）
- `tests/try_calc.py` 改为不依赖本机路径，并修复独立运行时导入包触发 MCDR import 的问题
- 测试新增：元数据一致性、旧目录迁移
- 确认示例 ROM 为 24 位（蓝 11 + 角 2 + 红 11）；早期文字里的「23 位」是笔误

## 1.0.1 — 2026-12-06

- 修复 `!!pc reload` 崩溃：`CommandSource.get_server()` 返回的只读 `ServerInterface`
  没有 `get_data_folder()`，改为使用 `on_load` 时保存的 `PluginServerInterface`
- 测试补回归：`get_server()` 替身改为只读空壳

## 1.0.0 — 2026-12-06

- 首个版本：y 截面 / 地面两种模式，按炮配置解算并输出红/蓝/方向与 ROM 位串
- 纯 Python 弹道核心（移植自 PearlCalculatorRS `pearl_calculator_core`）
- 多炮配置热加载、别名、手动 ROM 命令、可点击的 [选择] 与悬停挡位表

# 更新记录

版本号遵循语义化：`主版本.次版本.修订号`。每次交付都带版本号，`.mcdr` 文件名里能直接看出来。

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

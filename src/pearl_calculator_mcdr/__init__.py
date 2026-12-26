"""MCDReforged 珍珠炮解算插件。

用户流程：
    !!pc calc <炮> <x> <z>        地面落点（不拦截）
    !!pc calc <炮> <x> <y> <z>    y 截面拦截
    !!pc pick <序号>              选一条，出 ROM 摆放

设计取舍：
- 弹道计算是纯 Python 移植（calc_core），不依赖 Node/WASM，Linux 上开箱即用。
- 炮的配置全部放在 config/pearl_calculator_mcdr/cannons/ 里，运维直接丢文件，
  !!pc reload 热加载，不用重启 MCDR。
- 命令参数用 GreedyText 自己切分，因为 "2 个数字" 和 "3 个数字"
  在命令树上没法干净地区分，硬拆会在解析阶段报奇怪的错。
"""

from __future__ import annotations

import os
import time
from typing import Dict, List, Optional, Tuple

from mcdreforged.api.all import *

from . import calc_core, rom as rom_mod
from .cannon_data import Cannon, CannonError, WeakLoadRom, load_cannons

PLUGIN_ID = 'pearl_calculator_mcdr'
PLUGIN_VERSION = '1.3.3'
PREFIX = '!!pc'

DIRECTIONS = ('North', 'South', 'East', 'West')


class Config(Serializable):
    # 谁能用解算命令。0 = 所有人，2 = 管理员以上
    permission: int = 0
    # 重载配置的权限
    admin_permission: int = 3
    # 炮定义文件放哪（相对 data 目录）
    cannon_dir: str = 'cannons'
    # 聊天栏最多列几条方案
    max_results_shown: int = 6
    # 炮定义里没写时的默认值
    default_max_distance: float = 50.0
    default_max_ticks: int = 10000
    default_version: str = 'Post1212'


config = Config()
cannons: Dict[str, Cannon] = {}
load_errors: List[str] = []


# ---------------------------------------------------------------------------
# 加载
# ---------------------------------------------------------------------------
# 指令回调里拿不到 PluginServerInterface：
# CommandSource.get_server() 给的是只读的 ServerInterface，没有 get_data_folder()。
# 所以 on_load 时把插件侧的 server 记下来，重载配置时用它。
_server: Optional[PluginServerInterface] = None


def _cannon_dir(server: PluginServerInterface) -> str:
    return os.path.join(server.get_data_folder(), config.cannon_dir)


# 1.0.x 的插件 id 是 pearl_cannon，数据目录是 config/pearl_cannon。
# 1.1.0 改了 id，老服的炮配置会"突然消失"，启动时顺手帮它搬一次。
_OLD_DATA_DIR_NAME = 'pearl_cannon'


def _migrate_old_cannons(server: PluginServerInterface, new_dir: str) -> None:
    """旧的 config/pearl_cannon/cannons/ 里有文件、新目录为空时，复制过来。

    只复制不删除：万一迁移判断错了，旧文件还在原地。
    """
    try:
        import shutil

        data_root = os.path.dirname(server.get_data_folder().rstrip('/\\'))
        old_dir = os.path.join(data_root, _OLD_DATA_DIR_NAME, 'cannons')
        if not os.path.isdir(old_dir):
            return
        old_files = [f for f in os.listdir(old_dir) if f.lower().endswith('.json')]
        if not old_files:
            return
        if os.listdir(new_dir):
            return
        for f in old_files:
            shutil.copy2(os.path.join(old_dir, f), os.path.join(new_dir, f))
        server.logger.info(
            '已从旧目录 {} 复制 {} 个文件到 {}（旧目录保留，确认无误后可删）'.format(
                old_dir, len(old_files), new_dir))
    except Exception as e:  # 迁移失败不能拦住插件加载
        server.logger.warning('旧配置目录迁移失败（不影响使用，可手动复制）：{}'.format(e))


def reload_cannons(server: PluginServerInterface) -> Tuple[int, List[str]]:
    global cannons, load_errors
    defaults = {
        'max_distance': config.default_max_distance,
        'max_ticks': config.default_max_ticks,
        'version': config.default_version,
    }
    cannons, load_errors = load_cannons(_cannon_dir(server), defaults)
    for err in load_errors:
        server.logger.warning('炮配置加载失败：{}'.format(err))
    server.logger.info('已加载 {} 门炮（{}）'.format(len(cannons), ', '.join(cannons) or '空'))
    return len(cannons), load_errors


def on_load(server: PluginServerInterface, old):
    global config, _server
    _server = server
    config = server.load_config_simple(target_class=Config, file_name='config.json')
    server.save_config_simple(config, file_name='config.json')

    cdir = _cannon_dir(server)
    os.makedirs(cdir, exist_ok=True)
    _migrate_old_cannons(server, cdir)

    reload_cannons(server)
    register_commands(server)

    server.register_help_message(PREFIX, '珍珠炮解算：!!pc calc <炮> <x> <z>', permission=config.permission)
    if not cannons:
        server.logger.warning(
            '还没有任何炮配置。把炮定义 JSON 放到 {} 后执行 !!pc reload'.format(cdir)
        )


def on_unload(server: PluginServerInterface):
    pass


# ---------------------------------------------------------------------------
# 会话：每个玩家记一份最近一次解算结果
# ---------------------------------------------------------------------------
class Session:
    __slots__ = ('cannon', 'results', 'target', 'dest_y', 'stamp')

    def __init__(self, cannon: Cannon, results: list, target: Tuple[float, float],
                 dest_y: Optional[float]):
        self.cannon = cannon
        self.results = results
        self.target = target
        self.dest_y = dest_y
        self.stamp = time.time()


_sessions: Dict[str, Session] = {}


def _session_key(src: CommandSource) -> str:
    return src.player or '__console__'


def _get_session(src: CommandSource) -> Optional[Session]:
    s = _sessions.get(_session_key(src))
    # 半小时没动过就当过期，避免占着内存
    if s and time.time() - s.stamp > 1800:
        _sessions.pop(_session_key(src), None)
        return None
    return s


# ---------------------------------------------------------------------------
# 文本渲染
# ---------------------------------------------------------------------------
def _find_cannon(token: str) -> Optional[Cannon]:
    for c in cannons.values():
        if c.matches(token):
            return c
    return None


def _fmt_num(v: float) -> str:
    return ('%.2f' % v).rstrip('0').rstrip('.')


def _render_results(src: CommandSource, sess: Session, shown: int):
    cannon = sess.cannon
    x, z = sess.target
    out = RTextList()
    mode = 'y={} 截面'.format(_fmt_num(sess.dest_y)) if sess.dest_y is not None else '地面落点'
    out.append(RText('[珍珠炮] ', RColor.gold))
    out.append(RText('{}'.format(cannon.name), RColor.white))
    out.append(RText(' → ({}, {}, {})  '.format(
        _fmt_num(x), _fmt_num(sess.dest_y) if sess.dest_y is not None else '-', _fmt_num(z)),
        RColor.gray))
    out.append(RText('[{}]'.format(mode), RColor.dark_aqua))
    out.append('\n')

    for i, r in enumerate(sess.results[:shown], start=1):
        line = RTextList()
        line.append(RText('{}. '.format(i), RColor.dark_aqua))
        line.append(RText(r.direction, RColor.white))
        line.append(RText('  蓝 ', RColor.gray))
        line.append(RText(str(r.blue), RColor.yellow))
        line.append(RText(' 红 ', RColor.gray))
        line.append(RText(str(r.red), RColor.yellow))
        if r.vertical:
            line.append(RText(' 竖 ', RColor.gray))
            line.append(RText(str(r.vertical), RColor.yellow))
        line.append(RText('  偏差 ', RColor.gray))
        line.append(RText(_fmt_num(r.distance), RColor.green))
        # 落点/角度挂在 t= 这一段上（RTextList 的 hover 只会作用在空 header 上，没用）
        line.append(
            RText(' 格  t={}'.format(r.tick), RColor.dark_gray).set_hover_text(
                '落点 ({}, {}, {})\n偏航 {}°  俯仰 {}°'.format(
                    _fmt_num(r.end_pos.x + cannon.pearl_x), _fmt_num(r.end_pos.y),
                    _fmt_num(r.end_pos.z + cannon.pearl_z),
                    _fmt_num(r.yaw), _fmt_num(r.pitch))
            )
        )
        line.append('  ')
        line.append(
            RText('[选择]', RColor.green)
            .set_click_event(RAction.run_command, '{} pick {}'.format(PREFIX, i))
            .set_hover_text('按这个方案生成 ROM 摆放')
        )
        out.append(line)
        out.append('\n')

    if len(sess.results) > shown:
        out.append(RText('… 还有 {} 条方案，用 !!pc pick <序号> 直接选\n'.format(
            len(sess.results) - shown), RColor.dark_gray))
    out.append(RText('共 {} 条方案，偏差由小到大。'.format(len(sess.results)), RColor.gray))
    src.reply(out)


def _render_weak_rom(src: CommandSource, cannon: Cannon, res, idx: int, total: int):
    """弱加载炮：先给红蓝两阶段算式，再按实物柱序给出上下两层可照摆的位。"""
    rom = cannon.rom
    out = RTextList()
    out.append(RText('[珍珠炮] ', RColor.gold))
    out.append(RText(cannon.name, RColor.white))
    out.append(RText('  弱加载', RColor.aqua))
    out.append(RText('  方案 {}/{}  '.format(idx, total), RColor.gray))
    out.append(RText(res.direction, RColor.aqua))
    out.append(RText('  蓝 ', RColor.gray))
    out.append(RText(str(res.blue), RColor.yellow))
    out.append(RText('  红 ', RColor.gray))
    out.append(RText(str(res.red), RColor.yellow))
    out.append('\n')

    # 逻辑计算顺序：每色先用倍率位扣掉大数，再用标准位补齐整数余数。
    for color, label, target in (('blue', '蓝组', res.blue), ('red', '红组', res.red)):
        choice = res.choices[color]
        mult_expr = ' + '.join(
            '{}×{}'.format(item['weight'], rom.factor) for item in choice['multiplier']
        ) or '无'
        std_expr = ' + '.join(str(item['weight']) for item in choice['standard']) or '无'
        out.append(RText('{} '.format(label), RColor.gray))
        out.append(RText(str(target), RColor.yellow))
        out.append(RText(' = 倍率位 ', RColor.gray))
        out.append(RText(mult_expr, RColor.white))
        out.append(RText('（{}）；标准位 '.format(choice['multiplier_total']), RColor.gray))
        out.append(RText(std_expr, RColor.white))
        out.append(RText('（{}）'.format(choice['standard_total']), RColor.gray))
        out.append('\n')

    dir_cols = [c for c in res.columns if c['role'] == 'direction']
    red_dir = ' '.join('{}={}'.format(c['label'], c['red_bit']) for c in dir_cols)
    blue_dir = ' '.join('{}={}'.format(c['label'], c['blue_bit']) for c in dir_cols)
    four = ''.join(str(c['red_bit']) for c in dir_cols) + ''.join(str(c['blue_bit']) for c in dir_cols)
    out.append(RText('方向 ', RColor.gray))
    out.append(RText(res.direction, RColor.aqua))
    out.append(RText('  红位 ', RColor.gray))
    out.append(RText(red_dir, RColor.red))
    out.append(RText('  蓝位 ', RColor.gray))
    out.append(RText(blue_dir, RColor.aqua))
    out.append(RText('  四位(红+蓝) ', RColor.gray))
    out.append(RText(four, RColor.aqua))
    out.append('\n')

    layer_cn = {'red': '红', 'blue': '蓝'}
    upper_cn, lower_cn = layer_cn[rom.upper], layer_cn[rom.lower]
    out.append(RText('ROM 柱序（上层{}｜下层{}，从左到右，共{}柱）'.format(
        upper_cn, lower_cn, rom.column_count), RColor.gold))
    out.append('\n')

    role_cn = {'standard': '标准', 'multiplier': '倍率', 'direction': '方向'}
    runs = []
    for col in res.columns:
        if runs and runs[-1][0]['role'] == col['role']:
            runs[-1].append(col)
        else:
            runs.append([col])
    for run in runs:
        role = run[0]['role']
        numbers = [c['number'] for c in run]
        span = '柱{}'.format(numbers[0]) if len(numbers) == 1 else '柱{}–{}'.format(numbers[0], numbers[-1])
        line = RTextList()
        line.append(RText('{} {}'.format(role_cn[role], span), RColor.gold))
        if role == 'direction':
            line.append(RText('  ' + ' '.join(c['label'] for c in run), RColor.white))
        else:
            red_weights = [c['red_weight'] for c in run]
            blue_weights = [c['blue_weight'] for c in run]
            if red_weights == blue_weights:
                line.append(RText('  权 ', RColor.gray))
                line.append(RText(str(red_weights), RColor.white))
            else:
                line.append(RText('  红权 ', RColor.gray))
                line.append(RText(str(red_weights), RColor.white))
                line.append(RText(' 蓝权 ', RColor.gray))
                line.append(RText(str(blue_weights), RColor.white))
            if role == 'multiplier':
                line.append(RText('  ×{}'.format(rom.factor), RColor.yellow))
        out.append(line)
        out.append('\n')
        for layer, cn, palette in (('upper', upper_cn, 'red' if rom.upper == 'red' else 'aqua'),
                                   ('lower', lower_cn, 'red' if rom.lower == 'red' else 'aqua')):
            out.append(RText('  {}{} '.format('上层' if layer == 'upper' else '下层', cn), RColor.gray))
            bits = RText(''.join(str(c[layer + '_bit']) for c in run), RColor.red if palette == 'red' else RColor.aqua)
            out.append(bits)
            out.append('\n')

    out.append(RText('整串（上层后接下层，共{}位）'.format(len(res.flat)), RColor.gray))
    out.append(
        RText(res.flat, RColor.white)
        .set_click_event(RAction.suggest_command, res.flat)
        .set_hover_text('点击把整串放进聊天框，方便复制')
    )
    src.reply(out)

def _render_rom(src: CommandSource, cannon: Cannon, res: rom_mod.RomResult, idx: int, total: int):
    if getattr(res, 'is_weak', False):
        _render_weak_rom(src, cannon, res, idx, total)
        return
    out = RTextList()
    out.append(RText('[珍珠炮] ', RColor.gold))
    out.append(RText(cannon.name, RColor.white))
    out.append(RText('  方案 {}/{}  '.format(idx, total), RColor.gray))
    out.append(RText(res.direction, RColor.aqua))
    out.append(RText('  蓝 ', RColor.gray))
    out.append(RText(str(res.blue), RColor.yellow))
    out.append(RText('  红 ', RColor.gray))
    out.append(RText(str(res.red), RColor.yellow))
    if res.vertical:
        out.append(RText('  竖 ', RColor.gray))
        out.append(RText(str(res.vertical), RColor.yellow))
    out.append('\n')

    for name, values, bits, text in res.sections:
        if name == 'angle':
            out.append(RText('打角器 ', RColor.gray))
            out.append(RText(text, RColor.aqua))
            out.append(RText(' → {}'.format(res.direction), RColor.gray))
            out.append(RText('   ({}→{})'.format(text, res.direction),
                             RColor.dark_gray))
            out.append('\n')
            continue

        count = res.blue if name == 'blue' else res.red
        table = cannon.rom.blue_values if name == 'blue' else cannon.rom.red_values
        label = '蓝组' if name == 'blue' else '红组'
        out.append(RText('{} '.format(label), RColor.gray))
        out.append(RText('{}'.format(count), RColor.yellow))
        out.append(RText(' = {}'.format(rom_mod.decomposition_text(count, table)), RColor.white))
        out.append('\n  ')
        # 位串用悬停显示挡位表，避免聊天栏一行塞不下
        out.append(
            RText(text, RColor.green)
            .set_hover_text('对应挡位：{}'.format(', '.join(str(v) for v in values)))
        )
        out.append(RText('   ({})'.format(', '.join(str(v) for v in values)), RColor.dark_gray))
        out.append('\n')

    out.append(RText('ROM ', RColor.gold))
    out.append(
        RText(res.grouped, RColor.white)
        .set_click_event(RAction.suggest_command, res.flat)
        .set_hover_text('点击把整串放进聊天框，方便复制')
    )
    out.append(RText('  ({} 位)'.format(len(res.flat)), RColor.dark_gray))
    src.reply(out)


# ---------------------------------------------------------------------------
# 命令
# ---------------------------------------------------------------------------
def _require_cannon(src: CommandSource, token: str) -> Optional[Cannon]:
    cannon = _find_cannon(token)
    if cannon is None:
        names = ', '.join(cannons) if cannons else '（无）'
        src.reply(RText('没有这门炮：{}。已加载：{}'.format(token, names), RColor.red))
    return cannon


def _parse_coords(raw: str) -> Tuple[Optional[List[float]], Optional[str]]:
    parts = [p for p in raw.replace(',', ' ').split() if p]
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return None, '坐标必须是数字，收到：{}'.format(raw)
    if len(nums) not in (2, 3):
        return None, '坐标要写 2 个（x z）或 3 个（x y z），收到 {} 个'.format(len(nums))
    return nums, None


@new_thread('PearlCannon-Calc')
def cmd_calc(src: CommandSource, cannon_token: str, coords_raw: str):
    cannon = _require_cannon(src, cannon_token)
    if cannon is None:
        return
    nums, err = _parse_coords(coords_raw)
    if err:
        src.reply(RText(err, RColor.red))
        return

    if len(nums) == 3:
        x, y, z = nums
    else:
        x, z = nums
        y = None

    t0 = time.time()
    try:
        results = calc_core.calculate_tnt_amount(
            cannon, x, z, y,
            max_ticks=cannon.max_ticks,
            max_distance=cannon.max_distance,
            version=cannon.version,
        )
    except Exception as e:
        src.reply(RText('解算出错：{}: {}'.format(type(e).__name__, e), RColor.red))
        raise
    cost = time.time() - t0

    if not results:
        src.reply(RText(
            '{} 在 {} 格内没有可行方案（目标 {} {} {}）。'.format(
                cannon.name, _fmt_num(cannon.max_distance),
                _fmt_num(x), _fmt_num(y) if y is not None else '-', _fmt_num(z)),
            RColor.yellow))
        return

    sess = Session(cannon, results, (x, z), y)
    _sessions[_session_key(src)] = sess
    _render_results(src, sess, max(1, config.max_results_shown))
    src.reply(RText('耗时 {:.2f}s'.format(cost), RColor.dark_gray))


def cmd_pick(src: CommandSource, index: int):
    sess = _get_session(src)
    if sess is None:
        src.reply(RText('还没有解算结果，先 !!pc calc <炮> <x> <z>', RColor.red))
        return
    if not 1 <= index <= len(sess.results):
        src.reply(RText('序号超出范围：1~{}'.format(len(sess.results)), RColor.red))
        return

    r = sess.results[index - 1]
    if sess.cannon.rom is None:
        src.reply(RText('生成 ROM 失败：{}'.format(sess.cannon.rom_missing_reason), RColor.red))
        return
    try:
        res = rom_mod.build(sess.cannon.rom, r.red, r.blue, r.direction, r.vertical)
    except CannonError as e:
        src.reply(RText('生成 ROM 失败：{}'.format(e), RColor.red))
        return
    _render_rom(src, sess.cannon, res, index, len(sess.results))


@new_thread('PearlCannon-Rom')
def cmd_rom(src: CommandSource, cannon_token: str, red: int, blue: int, direction: Optional[str]):
    cannon = _require_cannon(src, cannon_token)
    if cannon is None:
        return
    if red < 0 or blue < 0:
        src.reply(RText('红/蓝数量不能是负数', RColor.red))
        return

    # 手动生成时必须由玩家明确给出方向：不同方向的打角器/方向位不同，
    # 不再按默认红组角静默补一个方向。方向参数只接受 ASCII 英文全称。
    if direction is None or not direction.strip():
        src.reply(RText('手动生成 ROM 必须写方向：North / South / East / West', RColor.red))
        return
    direction = {k.lower(): k for k in DIRECTIONS}.get(direction.strip().lower())
    if direction is None:
        src.reply(RText('方向只能是 North / South / East / West（英文，不区分大小写）', RColor.red))
        return

    if cannon.rom is None:
        src.reply(RText('生成 ROM 失败：{}'.format(cannon.rom_missing_reason), RColor.red))
        return
    try:
        res = rom_mod.build(cannon.rom, red, blue, direction)
    except CannonError as e:
        src.reply(RText('生成 ROM 失败：{}'.format(e), RColor.red))
        return
    _render_rom(src, cannon, res, 1, 1)


def cmd_list(src: CommandSource):
    if not cannons:
        src.reply(RText('还没有任何炮配置，放到 {}/ 后 !!pc reload'.format(
            config.cannon_dir), RColor.yellow))
        return
    # 一门炮一条消息：炮多的时候单条 tellraw 太长会被客户端截断
    src.reply(RText('[珍珠炮] 已加载 {} 门：'.format(len(cannons)), RColor.gold))
    for c in cannons.values():
        line = RTextList(RText('- {}'.format(c.name), RColor.white))
        rom_desc = c.rom.describe() if c.rom is not None else '仅计算·未配置弱加载 ROM'
        line.append(RText('  珍珠({}, {})  {}  偏差上限 {}'.format(
            _fmt_num(c.pearl_x), _fmt_num(c.pearl_z), rom_desc,
            _fmt_num(c.max_distance)), RColor.gray))
        if c.aliases:
            line.append(RText('  别名: {}'.format(', '.join(c.aliases)), RColor.dark_gray))
        src.reply(line)


def cmd_info(src: CommandSource, cannon_token: str):
    cannon = _require_cannon(src, cannon_token)
    if cannon is None:
        return
    rom = cannon.rom
    out = RTextList(RText('[珍珠炮] {}\n'.format(cannon.name), RColor.gold))
    out.append(RText('珍珠位置  x={} z={}  (y={})\n'.format(
        _fmt_num(cannon.pearl_x), _fmt_num(cannon.pearl_z),
        _fmt_num(cannon.config_pearl.y)), RColor.gray))
    m = cannon.pearl_motion
    out.append(RText('珍珠初速  ({}, {}, {})\n'.format(
        _fmt_num(m.x), _fmt_num(m.y), _fmt_num(m.z)), RColor.gray))
    out.append(RText('红组默认角 {}  蓝组默认角 {}\n'.format(
        cannon.default_red_direction, cannon.default_blue_direction), RColor.gray))

    if rom is None:
        out.append(RText('计算模式  弱加载（Accumulation）\n', RColor.gray))
        out.append(RText('ROM 状态  未配置（仅弹道计算）\n', RColor.yellow))
        out.append(RText('说明  {}\n'.format(cannon.rom_missing_reason), RColor.gray))
    elif isinstance(rom, WeakLoadRom):
        layer = {'red': '红', 'blue': '蓝'}
        out.append(RText('计算模式  Accumulation（弱加载）\n', RColor.gray))
        out.append(RText('ROM 排布  {}\n'.format(rom.describe()), RColor.gray))
        out.append(RText('ROM 来源  {}\n'.format(rom.provenance), RColor.gray))
        out.append(RText('实物分层  上层{}  下层{}（每柱上下各一位）\n'.format(
            layer[rom.upper], layer[rom.lower]), RColor.gray))
        role_cn = {'standard': '标准', 'multiplier': '倍率', 'direction': '方向'}
        out.append(RText('物理柱序（从左到右）\n', RColor.gray))
        runs = []
        for col in rom.columns:
            if runs and runs[-1][0]['role'] == col['role']:
                runs[-1].append(col)
            else:
                runs.append([col])
        for run in runs:
            role = run[0]['role']
            numbers = [c['number'] for c in run]
            span = '柱{}'.format(numbers[0]) if len(numbers) == 1 else '柱{}–{}'.format(numbers[0], numbers[-1])
            detail = '列标 ' + ' '.join(c['label'] for c in run) if role == 'direction' else ''
            if role != 'direction':
                rw = [c['red'] for c in run]
                bw = [c['blue'] for c in run]
                weights = str(rw) if rw == bw else '红{} 蓝{}'.format(rw, bw)
                detail = '权 {}'.format(weights)
                if role == 'multiplier':
                    detail += '，每档 ×{}'.format(rom.factor)
            out.append(RText('  {} {}  {}\n'.format(role_cn[role], span, detail), RColor.gray))
        labels = [c['label'] for c in rom.columns if c['role'] == 'direction']
        out.append(RText('方向位对照（红位 + 蓝位合查，四位顺序为红后蓝）\n', RColor.gray))
        for d in ('North', 'South', 'East', 'West'):
            row = rom.directions[d]
            red_text = ' '.join('{}={}'.format(label, bit) for label, bit in zip(labels, row['red']))
            blue_text = ' '.join('{}={}'.format(label, bit) for label, bit in zip(labels, row['blue']))
            four = ''.join(map(str, row['red'])) + ''.join(map(str, row['blue']))
            out.append(RText('  {}  红 {}  蓝 {}  四位 {}\n'.format(
                d, red_text, blue_text, four), RColor.gray))
        red_max, blue_max = rom.max_tnt_for('red'), rom.max_tnt_for('blue')
        out.append(RText('理论最大 TNT  红 {}  蓝 {}\n'.format(red_max, blue_max), RColor.gray))
        if rom.max_tnt is not None:
            note = '' if red_max == blue_max == rom.max_tnt else '（仅参考，与按权重算出的容量不同）'
            out.append(RText('标定参考 MaxTNT {}{}\n'.format(rom.max_tnt, note), RColor.gray))
    else:
        out.append(RText('ROM 排布  {}\n'.format(rom.describe()), RColor.gray))
        if getattr(rom, 'derived_from_bit_template', False):
            out.append(RText('ROM 来源  计算器配置内嵌 Bit 模板（自动推导）\n', RColor.gray))
        if 'blue' in rom.layout:
            out.append(RText('蓝挡位  {}\n'.format(', '.join(map(str, rom.blue_values))), RColor.gray))
        if 'red' in rom.layout:
            out.append(RText('红挡位  {}\n'.format(', '.join(map(str, rom.red_values))), RColor.gray))
        if 'angle' in rom.layout:
            out.append(RText('打角器  {}\n'.format('  '.join(
                '{}→{}'.format(k, v) for k, v in sorted(rom.angle.items()))), RColor.gray))
    max_label = 'MaxTNT(仅参考，弱加载解算不按它截断)' if cannon.is_accumulation else '最大TNT'
    out.append(RText('偏差上限 {} 格  版本 {}  {} {}\n'.format(
        _fmt_num(cannon.max_distance), cannon.version, max_label, cannon.max_tnt), RColor.gray))
    out.append(RText('配置来源 {}\n'.format(os.path.basename(cannon.source_file)), RColor.dark_gray))
    if cannon.note:
        out.append(RText(cannon.note, RColor.dark_gray))
    src.reply(out)


def cmd_reload(src: CommandSource):
    if _server is None:
        src.reply(RText('插件还没加载完成，稍后再试', RColor.red))
        return
    n, errs = reload_cannons(_server)
    src.reply(RText('已加载 {} 门炮'.format(n), RColor.green))
    for e in errs:
        src.reply(RText('  ✗ {}'.format(e), RColor.red))


def cmd_help(src: CommandSource):
    # 欢迎页也靠这一条消息显示；不打开聊天栏时客户端只露出最后几行，
    # 所以开头用一行介绍，之后每条指令和说明写在同一行，整页不超过 10 行。
    out = RTextList()
    out.append(RText('【珍珠炮计算器】', RColor.gold))
    out.append(RText(' 解算红蓝 TNT 与打角器，生成可照摆的 ROM 位串\n', RColor.aqua))
    for cmd, desc in (
        ('{} help'.format(PREFIX), '打开本页帮助'),
        ('{} calc <炮> <x> <z>'.format(PREFIX), '算地面落点'),
        ('{} calc <炮> <x> <y> <z>'.format(PREFIX), '算 y 截面拦截'),
        ('{} pick <序号>'.format(PREFIX), '选方案出 ROM'),
        ('{} rom <炮> <红> <蓝> <方向>'.format(PREFIX), '直接出 ROM（方向写英文）'),
        ('{} list'.format(PREFIX), '看已加载的炮'),
        ('{} info <炮>'.format(PREFIX), '看某门炮的参数'),
        ('{} reload'.format(PREFIX), '重载炮配置'),
    ):
        out.append(RText(' {} '.format(cmd), RColor.aqua))
        out.append(RText(' {}'.format(desc), RColor.gray))
        if cmd != '{} reload'.format(PREFIX):
            out.append('\n')
    src.reply(out)


def register_commands(server: PluginServerInterface):
    def allowed(src: CommandSource) -> bool:
        return src.has_permission(config.permission)

    server.register_command(
        Literal(PREFIX).requires(allowed).runs(cmd_help)
        .then(Literal('help').runs(cmd_help))
        .then(Literal('list').runs(cmd_list))
        .then(Literal('calc')
              .then(Text('cannon')
                    .then(GreedyText('coords').runs(
                        lambda src, ctx: cmd_calc(src, ctx['cannon'], ctx['coords'])))))
        .then(Literal('pick')
              .then(Integer('index').runs(lambda src, ctx: cmd_pick(src, ctx['index']))))
        .then(Literal('rom')
              .then(Text('cannon')
                    .then(Integer('red')
                          .then(Integer('blue').runs(
                              lambda src, ctx: cmd_rom(src, ctx['cannon'], ctx['red'], ctx['blue'], None))
                                # 方向是最后一个参数：用 GreedyText 接收余下文本并自行 strip；
                                # 只接受 ASCII 英文全称，不猜测中文或其他输入。
                                .then(GreedyText('direction').runs(
                                    lambda src, ctx: cmd_rom(src, ctx['cannon'], ctx['red'],
                                                             ctx['blue'], ctx['direction'])))))))
        .then(Literal('info')
              .then(Text('cannon').runs(lambda src, ctx: cmd_info(src, ctx['cannon']))))
        .then(Literal('reload')
              .requires(lambda src: src.has_permission(config.admin_permission))
              .runs(cmd_reload))
    )

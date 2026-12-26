"""弱加载（Accumulation）与帮助页回归：纯逻辑 + 假 MCDR 命令链路。

运行：python tests/test_plugin.py（本文件也会被它调用）或单独运行本文件。
"""

import copy
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
sys.path.insert(0, os.path.join(HERE, 'stub'))
sys.path.insert(0, os.path.join(HERE, '..', 'src'))
sys.path.insert(0, HERE)

from test_plugin import FakeServer, FakeSource, check  # noqa: E402
from mcdreforged.api.all import RAction, RText  # noqa: E402

import pearl_calculator_mcdr as pc  # noqa: E402
from pearl_calculator_mcdr import calc_core, rom  # noqa: E402
from pearl_calculator_mcdr.cannon_data import Cannon, CannonError, WeakLoadRom  # noqa: E402

FIXTURES = os.path.join(HERE, 'fixtures')

# 完全自拟的小弱加载炮，用于验证显式格式与具体炮无关：
# 上层蓝、下层红；倍率列和方向列交错；红蓝在标准/倍率两侧的权重都不同。
TOY_RAW = {
    'upper': 'blue',
    'lower': 'red',
    'factor': 10,
    'columns': [
        {'role': 'multiplier', 'red': 2, 'blue': 3},
        {'role': 'standard', 'red': 1, 'blue': 1},
        {'role': 'direction', 'label': 'BIT1'},
        {'role': 'multiplier', 'red': 1, 'blue': 1},
        {'role': 'direction', 'label': 'BIT2'},
        {'role': 'standard', 'red': 2, 'blue': 3},
        {'role': 'standard', 'red': 4, 'blue': 2},
    ],
    'directions': {
        'North': {'red': [0, 0], 'blue': [0, 1]},
        'South': {'red': [1, 0], 'blue': [1, 1]},
        'East': {'red': [0, 0], 'blue': [1, 0]},
        'West': {'red': [0, 1], 'blue': [1, 1]},
    },
}


def load_fixtures(*names):
    """把真实导出配置复制到独立 data 目录，走 on_load 的完整加载链路。"""
    root = tempfile.mkdtemp(prefix='pc_weak_')
    cdir = os.path.join(root, 'cannons')
    os.makedirs(cdir)
    for name in names:
        shutil.copy(os.path.join(FIXTURES, name), cdir)
    server = FakeServer(root)
    pc.on_load(server, None)
    return root, server


def load_360_example():
    """复制 examples 里的 360 原始配置与炮定义，走正常的 on_load 加载链路。"""
    root = tempfile.mkdtemp(prefix='pc_weak_360_')
    cdir = os.path.join(root, 'cannons')
    os.makedirs(cdir)
    for name in ('360FTL-ELEVATE.json', '360FTL-ELEVATE.cannon.json'):
        shutil.copy(os.path.join(ROOT, 'examples', name), cdir)
    server = FakeServer(root)
    pc.on_load(server, None)
    return root, server


def load_raw_config(cfg, filename):
    root = tempfile.mkdtemp(prefix='pc_weak_cfg_')
    cdir = os.path.join(root, 'cannons')
    os.makedirs(cdir)
    with open(os.path.join(cdir, filename), 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False)
    server = FakeServer(root)
    pc.on_load(server, None)
    return root, server


def expect_cannon_error(label, func, needle):
    try:
        func()
    except CannonError as e:
        message = str(e)
        check(label, needle in message, message)
        return message
    check(label, False, '没有抛出 CannonError')
    return ''


def contribution(res, color):
    return sum(col[color + '_tnt'] for col in res.columns)


def find_clicks(node):
    result = []
    if isinstance(node, RText):
        if node.click is not None:
            result.append(node.click)
    elif hasattr(node, 'children'):
        for child in node.children:
            result.extend(find_clicks(child))
    return result


def test_help_page():
    print('[12] !!pc / !!pc help 欢迎页')
    root = tempfile.mkdtemp(prefix='pc_help_')
    try:
        server = FakeServer(root)
        pc.on_load(server, None)
        for line in ('!!pc', '!!pc help'):
            src = FakeSource(server=server)
            server.run(line, src)
            check('{} 只回复一条帮助消息'.format(line), len(src.messages) == 1, str(len(src.messages)))
            plain = src.messages[0].to_plain_text()
            rows = plain.splitlines()
            check('{} 共 9 行（不超过 10 行）'.format(line), len(rows) == 9, str(len(rows)))
            check('{} 首行是插件简介'.format(line), rows[0].startswith('【珍珠炮计算器】') and 'ROM' in rows[0], rows[0])
            commands = (
                ('!!pc help', '打开本页帮助'),
                ('!!pc calc <炮> <x> <z>', '算地面落点'),
                ('!!pc calc <炮> <x> <y> <z>', '算 y 截面拦截'),
                ('!!pc pick <序号>', '选方案出 ROM'),
                ('!!pc rom <炮> <红> <蓝> <方向>', '直接出 ROM（方向写英文）'),
                ('!!pc list', '看已加载的炮'),
                ('!!pc info <炮>', '看某门炮的参数'),
                ('!!pc reload', '重载炮配置'),
            )
            for i, (cmd, desc) in enumerate(commands, start=1):
                check('{} 第{}行指令与详解同行：{}'.format(line, i + 1, cmd), cmd in rows[i] and desc in rows[i], rows[i])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_360_fixture():
    print('[13] 360FTL-ELEVATE 真实弱加载配置、归一化与信息展示')
    root, server = load_fixtures('360FTL-ELEVATE.json')
    try:
        check('360 纯 RS 配置直接加载，无加载错误', list(pc.cannons) == ['360FTL-ELEVATE'] and pc.load_errors == [], str(pc.load_errors))
        c = pc.cannons['360FTL-ELEVATE']
        check('识别为弱加载 Accumulation', c.mode == 'Accumulation' and c.is_accumulation is True, c.mode)
        check('插件不内置 360 标定：只放原始 RS 配置时 rom=None', c.rom is None and 'weak_rom' in c.rom_missing_reason, repr(c.rom))
        check('未配置 weak_rom 的提示只指向炮定义示例', 'examples/360FTL-ELEVATE.cannon.json' in c.rom_missing_reason and '仍可 !!pc calc' in c.rom_missing_reason, c.rom_missing_reason)
        src = FakeSource(server=server)
        server.run('!!pc list', src)
        check('只放原始 360 配置时 list 标记仅计算', '360FTL-ELEVATE' in src.text and '仅计算·未配置弱加载 ROM' in src.text, src.text)
        src = FakeSource(server=server)
        server.run('!!pc info 360FTL-ELEVATE', src)
        check('只放原始 360 配置时 info 不伪造 ROM', '弱加载（Accumulation）' in src.text and 'ROM 状态  未配置（仅弹道计算）' in src.text and '内置' not in src.text, src.text)
        src = FakeSource(server=server)
        server.run('!!pc rom 360FTL-ELEVATE 99999 0 East', src)
        check('只放原始 360 配置时 rom 明确失败而不出位串', src.text.startswith('生成 ROM 失败：') and 'weak_rom' in src.text and '整串' not in src.text, src.text)
        expected = {
            'NorthWest': (-0.625, -0.625), 'NorthEast': (0.625, -0.625),
            'SouthWest': (-0.625, 0.625), 'SouthEast': (0.625, 0.625),
        }
        corners_ok = all(
            abs(c.corners[k].x - x) < 1e-12 and abs(c.corners[k].z - z) < 1e-12 and c.corners[k].y == 254.395
            for k, (x, z) in expected.items()
        )
        check('四角按 Offset=-0.135 归一化为 ±0.625，y 不变', corners_ok, str(c.corners))
        check('Offset 不改珍珠位置/初速', c.config_pearl.x == 0 and c.config_pearl.z == 0
              and abs(c.config_pearl.y - 254.24378615509798) < 1e-12 and c.pearl_motion.z > 6.4)
        check('MaxTNT 读取为 696320', c.max_tnt == 696320, str(c.max_tnt))
    finally:
        shutil.rmtree(root, ignore_errors=True)

    root, server = load_360_example()
    try:
        check('examples 原始配置 + 炮定义可直接加载且配置不重复', list(pc.cannons) == ['360FTL-ELEVATE'] and pc.load_errors == [], str(pc.load_errors))
        c = pc.cannons['360FTL-ELEVATE']
        check('使用示例里的显式 weak_rom', isinstance(c.rom, WeakLoadRom) and c.rom.provenance == '显式 weak_rom', repr(c.rom))
        check('示例 note 声明作者 Sea_Of_StarS丶与参考视频', 'Sea_Of_StarS丶' in c.note and 'https://www.bilibili.com/video/BV1H4Fcz9EiT' in c.note, c.note)
        layout = c.rom
        check('分层上红下蓝', layout.upper == 'red' and layout.lower == 'blue')
        check('标准12+方向2+倍率9=23柱 / 46位',
              (layout.count_role('standard'), layout.count_role('direction'), layout.count_role('multiplier'),
               layout.column_count, layout.total_bits) == (12, 2, 9, 23, 46), layout.describe())
        std = [1, 2, 3, 4, 100, 80, 80, 40, 20, 10, 680, 340]
        mult = [256, 128, 64, 32, 16, 8, 4, 2, 1]
        check('标准柱沿 +z 为 RedValues 反转，红蓝同表', layout.weights_for('red', 'standard') == std
              and layout.weights_for('blue', 'standard') == std, str(layout.weights_for('red', 'standard')))
        check('倍率柱沿 +z 为 MultiplierValues 原序，红蓝同表', layout.weights_for('red', 'multiplier') == mult
              and layout.weights_for('blue', 'multiplier') == mult, str(layout.weights_for('red', 'multiplier')))
        check('物理柱序：标准1–12，方向BIT1/BIT2在13–14，倍率15–23',
              [col['number'] for col in layout.columns if col['role'] == 'direction'] == [13, 14]
              and [col['label'] for col in layout.columns if col['role'] == 'direction'] == ['BIT1', 'BIT2']
              and layout.columns[0]['number'] == 1 and layout.columns[14]['number'] == 15)
        check('倍率因子 1360', layout.factor == 1360, str(layout.factor))
        expected_dirs = {
            'North': ((1, 1), (0, 1)), 'South': ((1, 0), (0, 0)),
            'East': ((0, 1), (0, 0)), 'West': ((1, 1), (1, 0)),
        }
        check('360 实物四位方向表逐项一致（红BIT1/BIT2、蓝BIT1/BIT2）', all(
            layout.directions[d]['red'] == red and layout.directions[d]['blue'] == blue
            for d, (red, blue) in expected_dirs.items()), str(layout.directions))
        check('理论最大 TNT 红蓝各 696320，与标定参考一致', layout.max_tnt_for('red') == 696320
              and layout.max_tnt_for('blue') == 696320 and layout.max_tnt == 696320)

        src = FakeSource(server=server)
        server.run('!!pc list', src)
        check('list 显示弱加载、上红下蓝、柱数和位数', '弱加载 上红下蓝 标准12+方向2+倍率9=23柱(46位)' in src.text, src.text)
        src = FakeSource(server=server)
        server.run('!!pc info 360FTL-ELEVATE', src)
        info = src.text
        for label, needle in (
            ('info 标出 Accumulation', 'Accumulation（弱加载）'),
            ('info 标出显式炮定义来源', 'ROM 来源  显式 weak_rom'),
            ('info 显示作者署名', 'Sea_Of_StarS丶'),
            ('info 显示上红下蓝', '上层红  下层蓝'),
            ('info 显示物理标准柱权序列', '标准 柱1–12  权 [1, 2, 3, 4, 100, 80, 80, 40, 20, 10, 680, 340]'),
            ('info 显示方向列位置和标签', '方向 柱13–14  列标 BIT1 BIT2'),
            ('info 显示倍率柱位置和每档贡献换算', '倍率 柱15–23  权 [256, 128, 64, 32, 16, 8, 4, 2, 1]，每档 ×1360'),
            ('info 北向真值', 'North  红 BIT1=1 BIT2=1  蓝 BIT1=0 BIT2=1  四位 1101'),
            ('info 南向真值', 'South  红 BIT1=1 BIT2=0  蓝 BIT1=0 BIT2=0  四位 1000'),
            ('info 东向真值', 'East  红 BIT1=0 BIT2=1  蓝 BIT1=0 BIT2=0  四位 0100'),
            ('info 西向真值', 'West  红 BIT1=1 BIT2=1  蓝 BIT1=1 BIT2=0  四位 1110'),
            ('info 显示红蓝理论容量', '理论最大 TNT  红 696320  蓝 696320'),
            ('info 注明累计上限只作参考', 'MaxTNT(仅参考，弱加载解算不按它截断) 696320'),
        ):
            check(label, needle in info, info)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_360_encoding():
    print('[14] 360FTL-ELEVATE 两阶段编码、容量边界与命令输出')
    cfg = json.load(open(os.path.join(FIXTURES, '360FTL-ELEVATE.json'), encoding='utf-8'))
    with open(os.path.join(ROOT, 'examples', '360FTL-ELEVATE.cannon.json'), encoding='utf-8') as f:
        example_def = json.load(f)
    toy_cannon = Cannon('360.json', {'name': '360FTL-ELEVATE', 'calculator': cfg,
                                     'weak_rom': copy.deepcopy(example_def['weak_rom'])})
    layout = toy_cannon.rom

    # 99999：倍率扣掉 99280，余 719 再拆成标准位；方向位不属于 TNT 贡献。
    res = rom.build(layout, 99999, 0, 'East')
    check('弱加载返回 WeakRomResult', getattr(res, 'is_weak', False) is True and len(res.columns) == 23)
    check('99999 东：上层红完整 23 位', res.upper_bits == '01110000111001001001001', res.upper_bits)
    check('99999 东：下层蓝全 0', res.lower_bits == '0' * 23 and res.blue_bits == '0' * 23, res.lower_bits)
    check('红蓝位串按层访问', res.red_bits == res.upper_bits and res.upper_bits == ''.join(
        str(col['upper_bit']) for col in res.columns))
    check('flat 为先上层后下层 46 位，grouped 以空格分层', len(res.flat) == 46 and res.flat == res.upper_bits + res.lower_bits
          and res.grouped == res.upper_bits + ' ' + res.lower_bits, res.flat)
    check('99999 的倍率选择为 64/8/1（乘以 1360）', [x['weight'] for x in res.choices['red']['multiplier']] == [64, 8, 1]
          and [x['column'] for x in res.choices['red']['multiplier']] == [17, 20, 23], str(res.choices['red']['multiplier']))
    check('99999 的倍率贡献 99280、标准贡献 719、余 0', res.choices['red']['multiplier_total'] == 99280
          and res.choices['red']['standard_total'] == 719 and res.choices['red']['remainder'] == 0)
    check('99999 的标准选择为 680/20/10/4/3/2', [x['weight'] for x in res.choices['red']['standard']] == [680, 20, 10, 4, 3, 2]
          and [x['column'] for x in res.choices['red']['standard']] == [11, 9, 10, 4, 3, 2], str(res.choices['red']['standard']))
    check('99999 的物理倍率位 001001001', res.upper_bits[14:23] == '001001001', res.upper_bits)
    check('99999 东：红方向位 01，蓝方向位 00', (res.column(13)['red_bit'], res.column(14)['red_bit'],
        res.column(13)['blue_bit'], res.column(14)['blue_bit']) == (0, 1, 0, 0))
    check('99999 实际逐柱贡献之和等于目标', contribution(res, 'red') == 99999 and contribution(res, 'blue') == 0)
    check('选中倍率柱的贡献带 factor：64×1360=87040', res.column(17)['red_tnt'] == 87040 and res.column(17)['red_weight'] == 64)
    check('标准柱只贡献原权重：第11柱680', res.column(11)['red_tnt'] == 680 and res.column(11)['red_bit'] == 1)

    # 重复 80 的并列选择按物理柱序稳定地取靠前一根。
    dup = rom.build(layout, 80, 0, 'East')
    check('两个80只选一个时稳定选物理柱序靠前的第6柱', [x['column'] for x in dup.choices['red']['standard']] == [6]
          and dup.column(6)['red_bit'] == 1 and dup.column(7)['red_bit'] == 0, str(dup.choices['red']))

    # 红蓝各自用各自的 TNT 总数独立选倍率位。
    res = rom.build(layout, 348500, 348160, 'West')
    check('红348500：倍率256贡献348160，余340由标准340补齐',
          [x['weight'] for x in res.choices['red']['multiplier']] == [256]
          and [x['weight'] for x in res.choices['red']['standard']] == [340]
          and res.choices['red']['multiplier_total'] == 348160 and res.choices['red']['standard_total'] == 340)
    check('蓝348160：同样选256，但标准位全不选', [x['weight'] for x in res.choices['blue']['multiplier']] == [256]
          and res.choices['blue']['standard'] == [] and res.choices['blue']['standard_total'] == 0)
    check('348500/348160 西：上层红位串', res.upper_bits == '00000000000111100000000', res.upper_bits)
    check('348500/348160 西：下层蓝位串', res.lower_bits == '00000000000010100000000', res.lower_bits)
    check('348500/348160 西：倍率256红蓝共用第15柱但独立激活', res.column(15)['red_bit'] == 1 and res.column(15)['blue_bit'] == 1
          and res.column(15)['red_tnt'] == 348160 and res.column(15)['blue_tnt'] == 348160)
    check('348500/348160：标准340只归红组，贡献分别闭合', res.column(12)['red_bit'] == 1 and res.column(12)['blue_bit'] == 0
          and contribution(res, 'red') == 348500 and contribution(res, 'blue') == 348160)
    check('西向方向位：红11、蓝10，按红后蓝合写1110', (res.column(13)['red_bit'], res.column(14)['red_bit'],
        res.column(13)['blue_bit'], res.column(14)['blue_bit']) == (1, 1, 1, 0))

    only = rom.build(layout, 348160, 0, 'North')
    check('仅 348160：只激活倍率256，标准位全0', [x['column'] for x in only.choices['red']['multiplier']] == [15]
          and only.choices['red']['standard'] == [] and contribution(only, 'red') == 348160)

    # 最大容量：所有倍率位贡献 694960，余 1360 恰好由全部标准位补齐。
    top = rom.build(layout, 696320, 696320, 'North')
    for color, label in (('red', '红'), ('blue', '蓝')):
        choice = top.choices[color]
        check('{}组满容：9个倍率位全选、贡献694960'.format(label), [x['weight'] for x in choice['multiplier']] == [256, 128, 64, 32, 16, 8, 4, 2, 1]
              and choice['multiplier_total'] == 694960, str(choice))
        check('{}组满容：12个标准位全选、余1360补齐'.format(label), [x['weight'] for x in choice['standard']] == [680, 340, 100, 80, 80, 40, 20, 10, 4, 3, 2, 1]
              and choice['standard_total'] == 1360 and contribution(top, color) == 696320)
        check('{}组满容：全部21个TNT柱激活'.format(label), all(col[color + '_bit'] == 1 for col in top.columns if col['role'] != 'direction'))
    check('696320 北：上层红 TNT柱全1，方向11，所以23位全1', top.upper_bits == '1' * 23, top.upper_bits)
    check('696320 北：下层蓝 TNT柱全1，方向01，第13位为0', top.lower_bits == '1' * 12 + '01' + '1' * 9, top.lower_bits)

    # 四方向逐一核对；零 TNT 仍要输出方向位，不能把这些位当成 TNT 挡位。
    expected = {
        'North': ((1, 1), (0, 1), '1101'), 'South': ((1, 0), (0, 0), '1000'),
        'East': ((0, 1), (0, 0), '0100'), 'West': ((1, 1), (1, 0), '1110'),
    }
    for d, (red_bits, blue_bits, four) in expected.items():
        got = rom.build(layout, 0, 0, d)
        red_pair = (got.column(13)['red_bit'], got.column(14)['red_bit'])
        blue_pair = (got.column(13)['blue_bit'], got.column(14)['blue_bit'])
        code = ''.join(map(str, red_pair + blue_pair))
        check('{} 方向表：红{} 蓝{} 合写{}；零TNT其余柱为0'.format(d, red_bits, blue_bits, four),
              got.direction == d and red_pair == red_bits and blue_pair == blue_bits and code == four
              and contribution(got, 'red') == 0 and contribution(got, 'blue') == 0)

    # 失败必须清楚指出颜色、贡献抵扣和缺口，不能输出少了余数的 ROM。
    msg = expect_cannon_error('红组 696321 超容报红组及缺口', lambda: rom.build(layout, 696321, 0, 'East'), '红组 696321')
    check('超容错误含倍率抵扣694960、余/标准1360、仍差1', '倍率位抵扣 694960' in msg and '标准位再抵扣 1360' in msg and '仍差 1' in msg, msg)
    expect_cannon_error('蓝组 696321 超容报蓝组，即使红组合法', lambda: rom.build(layout, 696320, 696321, 'East'), '蓝组 696321')
    expect_cannon_error('负数 TNT 被拒', lambda: rom.build(layout, -1, 0, 'East'), '非负整数')
    expect_cannon_error('布尔值不算 TNT 整数', lambda: rom.build(layout, True, 0, 'East'), '非负整数')
    expect_cannon_error('未知方向被拒', lambda: rom.build(layout, 0, 0, 'NorthEast'), '没有方向')
    expect_cannon_error('弱加载仍拒绝竖组', lambda: rom.build(layout, 0, 0, 'East', vertical=1), '竖组 TNT')

    root, server = load_360_example()
    try:
        src = FakeSource(server=server)
        server.run('!!pc rom 360FTL-ELEVATE 99999 0 East', src)
        plain = src.text
        check('!!pc rom 接受英文方向并输出弱加载渲染', len(src.messages) == 1 and '360FTL-ELEVATE  弱加载' in plain and 'East' in plain, plain)
        check('渲染红组倍率算式和标准算式', '红组 99999 = 倍率位 64×1360 + 8×1360 + 1×1360（99280）；标准位 680 + 20 + 10 + 4 + 3 + 2（719）' in plain, plain)
        check('渲染蓝组零选择', '蓝组 0 = 倍率位 无（0）；标准位 无（0）' in plain, plain)
        check('渲染方向红位/蓝位与四位码', '方向 East  红位 BIT1=0 BIT2=1  蓝位 BIT1=0 BIT2=0  四位(红+蓝) 0100' in plain, plain)
        check('渲染物理柱序标题（上红下蓝）', 'ROM 柱序（上层红｜下层蓝，从左到右，共23柱）' in plain, plain)
        check('渲染标准权重、方向标签、倍率权重及因子',
              '标准 柱1–12  权 [1, 2, 3, 4, 100, 80, 80, 40, 20, 10, 680, 340]\n  上层红 011100001110\n  下层蓝 000000000000' in plain
              and '方向 柱13–14  BIT1 BIT2\n  上层红 01\n  下层蓝 00' in plain
              and '倍率 柱15–23  权 [256, 128, 64, 32, 16, 8, 4, 2, 1]  ×1360\n  上层红 001001001\n  下层蓝 000000000' in plain, plain)
        check('渲染整串并可点击复制', '整串（上层后接下层，共46位）' + res_flat_for_99999() in plain, plain)
        clicks = find_clicks(src.messages[0])
        check('整串点击事件为 suggest_command 且值为46位 flat', clicks == [(RAction.suggest_command, res_flat_for_99999())], str(clicks))
        check('弱加载输出不再出现旧式打角器', '打角器' not in plain, plain)

        src = FakeSource(server=server)
        server.run('!!pc rom 360FTL-ELEVATE 348500 348160 west', src)
        plain = src.text
        check('!!pc rom 接受小写英文方向，红蓝不同目标按物理段逐层渲染', 'West' in plain
              and '标准 柱1–12  权 [1, 2, 3, 4, 100, 80, 80, 40, 20, 10, 680, 340]\n  上层红 000000000001\n  下层蓝 000000000000' in plain
              and '方向 柱13–14  BIT1 BIT2\n  上层红 11\n  下层蓝 10' in plain
              and '倍率 柱15–23  权 [256, 128, 64, 32, 16, 8, 4, 2, 1]  ×1360\n  上层红 100000000\n  下层蓝 100000000' in plain, plain)
        check('红蓝同时选同一倍率柱时两层位都为1，贡献可见', '蓝组 348160 = 倍率位 256×1360（348160）；标准位 无（0）' in plain
              and '红组 348500 = 倍率位 256×1360（348160）；标准位 340（340）' in plain, plain)

        src = FakeSource(server=server)
        server.run('!!pc rom 360FTL-ELEVATE 696321 0 East', src)
        check('命令超容回复生成ROM失败而不输出位串', src.text.startswith('生成 ROM 失败：红组 696321') and '整串' not in src.text, src.text)

        # 从弹道解算到选方案出实物 ROM 的完整链路。
        src = FakeSource(server=server)
        server.run('!!pc calc 360FTL-ELEVATE 1000 128 -1000', src)
        check('360 弱加载弹道可解算（蓝2 红29，东）', 'East  蓝 2 红 29' in src.text and '共 1 条方案' in src.text, src.text)
        before = len(src.messages)
        server.run('!!pc pick 1', src)
        check('pick 1 回复一条弱加载 ROM', len(src.messages) == before + 1, str(len(src.messages) - before))
        picked = src.messages[-1].to_plain_text()
        check('pick 输出红29倍率无、标准20+4+3+2；蓝2标准2',
              '红组 29 = 倍率位 无（0）；标准位 20 + 4 + 3 + 2（29）' in picked
              and '蓝组 2 = 倍率位 无（0）；标准位 2（2）' in picked, picked)
        check('pick 输出 23 柱两层与 46 位整串', 'ROM 柱序（上层红｜下层蓝，从左到右，共23柱）' in picked and len(find_clicks(src.messages[-1])[0][1]) == 46, picked)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def res_flat_for_99999():
    return '01110000111001001001001' + '0' * 23


def test_custom_and_validation():
    print('[15] 显式 weak_rom 与严格校验')
    root, server = load_fixtures('360FTL-ELEVATE.json')
    try:
        base_cfg = copy.deepcopy(pc.cannons['360FTL-ELEVATE'].config)
        toy = WeakLoadRom(TOY_RAW)
        check('显式 toy 可构造：上层蓝、下层红、交错柱、不同权重', toy.upper == 'blue' and toy.lower == 'red' and toy.factor == 10
              and toy.column_count == 7 and toy.total_bits == 14 and toy.max_tnt_for('red') == 37 and toy.max_tnt_for('blue') == 46,
              toy.describe())
        check('标准权重按物理柱序保留各颜色原始顺序', toy.weights_for('red', 'standard') == [1, 2, 4]
              and toy.weights_for('blue', 'standard') == [1, 3, 2] and toy.weights_for('red', 'multiplier') == [2, 1]
              and toy.weights_for('blue', 'multiplier') == [3, 1])
        toy_res = rom.build(toy, 23, 35, 'East')
        check('toy 红23：倍率2×10，标准2+1，稳定贪心跳过更大但不够扣的4',
              [(x['weight'], x['column'], x['tnt']) for x in toy_res.choices['red']['multiplier']] == [(2, 1, 20)]
              and [(x['weight'], x['column'], x['tnt']) for x in toy_res.choices['red']['standard']] == [(2, 6, 2), (1, 2, 1)]
              and toy_res.choices['red']['multiplier_total'] == 20 and toy_res.choices['red']['standard_total'] == 3, str(toy_res.choices))
        check('toy 蓝35：倍率3×10，标准3+2，各自用蓝权重',
              [(x['weight'], x['column'], x['tnt']) for x in toy_res.choices['blue']['multiplier']] == [(3, 1, 30)]
              and [(x['weight'], x['column'], x['tnt']) for x in toy_res.choices['blue']['standard']] == [(3, 6, 3), (2, 7, 2)]
              and toy_res.choices['blue']['multiplier_total'] == 30 and toy_res.choices['blue']['standard_total'] == 5, str(toy_res.choices))
        check('toy 上层蓝位串按物理柱序 1010011，下层红 1100010', toy_res.upper_bits == '1010011' and toy_res.lower_bits == '1100010'
              and toy_res.blue_bits == toy_res.upper_bits and toy_res.red_bits == toy_res.lower_bits,
              toy_res.upper_bits + ' / ' + toy_res.lower_bits)
        check('toy flat 先上层蓝后下层红，物理贡献闭合', toy_res.flat == '10100111100010' and len(toy_res.flat) == 14
              and contribution(toy_res, 'red') == 23 and contribution(toy_res, 'blue') == 35, toy_res.flat)
        check('toy 方向列在第3、5柱，East 红00/蓝10 写入各自物理位置',
              [(c['number'], c['label'], c['upper_bit'], c['lower_bit']) for c in toy_res.columns if c['role'] == 'direction']
              == [(3, 'BIT1', 1, 0), (5, 'BIT2', 0, 0)], str(toy_res.columns))
        check('toy 非TNT方向列不计贡献', toy_res.column(3)['red_tnt'] == 0 and toy_res.column(3)['blue_tnt'] == 0
              and toy_res.column(3)['red_weight'] is None and toy_res.column(3)['blue_weight'] is None)

        # 总容量看似够，但倍率扣完后的余数标准位补不上，仍须明确报错。
        gap_raw = copy.deepcopy(TOY_RAW)
        gap_raw['factor'] = 20
        gap = WeakLoadRom(gap_raw)
        msg = expect_cannon_error('倍率后余数无法补齐时明确失败（非仅总容量判断）', lambda: rom.build(gap, 15, 0, 'East'), '红组 15')
        check('无法补齐的错误说明余数和缺口', '倍率位抵扣 0 后余 15' in msg and '标准位再抵扣 7' in msg and '仍差 8' in msg, msg)

        # Cannon 集成：显式 weak_rom 生效，且不修改原配置。
        cfg_toy = copy.deepcopy(base_cfg)
        toy_cannon = Cannon('toy.json', {'name': 'ToyWeak', 'calculator': cfg_toy, 'weak_rom': copy.deepcopy(TOY_RAW)})
        check('Cannon 使用显式 weak_rom 的上层/倍率标定', toy_cannon.is_accumulation and isinstance(toy_cannon.rom, WeakLoadRom)
              and toy_cannon.rom.factor == 10 and toy_cannon.rom.upper == 'blue', toy_cannon.rom.describe())
        check('显式 weak_rom 来源标为项目自有格式', toy_cannon.rom.provenance == '显式 weak_rom')
        src = FakeSource()
        pc._render_rom(src, toy_cannon, toy_res, 1, 1)
        plain = src.text
        check('toy 渲染按上层蓝／下层红和实际交错柱序', 'ROM 柱序（上层蓝｜下层红，从左到右，共7柱）' in plain, plain)
        needles = ['倍率 柱1', '标准 柱2', '方向 柱3', '倍率 柱4', '方向 柱5', '标准 柱6–7']
        positions = [plain.index(n) for n in needles]
        check('toy 渲染保持 倍率→标准→方向→倍率→方向→标准 物理交错顺序，不按角色重排', positions == sorted(positions), str(positions))
        check('toy 红蓝权重不同时分别显示，倍率列仍标因子×10', '倍率 柱1  红权 [2] 蓝权 [3]  ×10' in plain
              and '标准 柱2  权 [1]' in plain and '标准 柱6–7  红权 [2, 4] 蓝权 [3, 2]' in plain, plain)
        check('toy 各物理段上下层位串正确', '倍率 柱1  红权 [2] 蓝权 [3]  ×10\n  上层蓝 1\n  下层红 1' in plain
              and '方向 柱3  BIT1\n  上层蓝 1\n  下层红 0' in plain
              and '标准 柱6–7  红权 [2, 4] 蓝权 [3, 2]\n  上层蓝 11\n  下层红 10' in plain, plain)
        check('toy 整串仍先上层后下层', '整串（上层后接下层，共14位）' + toy_res.flat in plain, plain)

        # 显式声明互斥和适用模式。
        expect_cannon_error('weak_rom 与旧式 rom 同时填写报错', lambda: Cannon('bad.json', {
            'calculator': copy.deepcopy(base_cfg), 'weak_rom': copy.deepcopy(TOY_RAW), 'rom': {'layout': []}}), '不能同时填写')
        expect_cannon_error('weak_rom 与空的旧式 rom 对象也不能同时出现', lambda: Cannon('bad.json', {
            'calculator': copy.deepcopy(base_cfg), 'weak_rom': copy.deepcopy(TOY_RAW), 'rom': {}}), '不能同时填写')
        std_cfg = copy.deepcopy(base_cfg)
        std_cfg['Mode'] = 'Standard'
        expect_cannon_error('Standard 炮不能使用 weak_rom', lambda: Cannon('bad.json', {
            'calculator': std_cfg, 'weak_rom': copy.deepcopy(TOY_RAW)}), '只适用于 Mode=Accumulation')
        expect_cannon_error('Accumulation 的 weak_rom 内容错误要加载时报出，不能静默', lambda: Cannon('bad.json', {
            'calculator': copy.deepcopy(base_cfg), 'weak_rom': {'columns': []}}), 'columns 必须是非空数组')
        parsed = WeakLoadRom(copy.deepcopy(TOY_RAW))
        alt = copy.deepcopy(TOY_RAW)
        alt['directions'] = {'北': {'red': [0, 0], 'blue': [0, 1]}, '南': {'red': [1, 0], 'blue': [1, 1]},
                             'East': {'red': [0, 0], 'blue': [1, 0]}, 'West': {'red': [0, 1], 'blue': [1, 1]}}
        alt['max_tnt'] = 46
        norm = WeakLoadRom(alt)
        check('方向表接受中文键并规范化，max_tnt可选', norm.directions == parsed.directions and norm.max_tnt == 46)

        def invalid(label, mutate, needle):
            raw = copy.deepcopy(TOY_RAW)
            replacement = mutate(raw)
            if replacement is not None:
                raw = replacement
            expect_cannon_error(label, lambda: WeakLoadRom(raw), needle)

        invalid('weak_rom 非对象被拒', lambda r: [], '必须是对象')
        invalid('upper/lower 必须分别为红蓝', lambda r: r.update(upper='red', lower='red'), '必须分别是红、蓝')
        invalid('upper 非 red/blue 被拒', lambda r: r.update(upper='green'), '只能是 red 或 blue')
        invalid('factor=0 被拒', lambda r: r.update(factor=0), 'factor 必须是')
        invalid('factor 负数被拒', lambda r: r.update(factor=-10), 'factor 必须是')
        invalid('factor 布尔被拒', lambda r: r.update(factor=True), 'factor 必须是')
        invalid('columns 必须非空数组', lambda r: r.update(columns=[]), '非空数组')
        invalid('columns 非数组被拒', lambda r: r.update(columns={}), '非空数组')
        invalid('column 非对象被拒', lambda r: r['columns'].__setitem__(0, 'standard'), '必须是对象')
        invalid('未知 role 被拒', lambda r: r['columns'][1].update(role='tnt'), 'role 只能是 standard/multiplier/direction')
        invalid('缺少 direction 列被拒', lambda r: r.update(columns=[{'role': 'standard', 'red': 1, 'blue': 1}, {'role': 'multiplier', 'red': 1, 'blue': 1}]), '至少要有一列 role=direction')
        invalid('只有 direction 没有 TNT 列被拒', lambda r: r.update(columns=[r['columns'][2], r['columns'][4]]), '没有 standard/multiplier 的 TNT 权重列')
        invalid('direction.label 空串被拒', lambda r: r['columns'][2].update(label='  '), 'label 必须是非空字符串')
        invalid('标准权重 red=0 被拒', lambda r: r['columns'][1].update(red=0), '.red 必须是')
        invalid('标准权重 blue 负数被拒', lambda r: r['columns'][1].update(blue=-1), '.blue 必须是')
        invalid('权重布尔被拒', lambda r: r['columns'][5].update(red=True), '.red 必须是')
        invalid('权重浮点被拒', lambda r: r['columns'][5].update(blue=2.0), '.blue 必须是')
        invalid('缺少某颜色权重被拒', lambda r: (r['columns'][5].pop('blue'), None)[1], '.blue 必须是')
        invalid('权重超过 u32 被拒', lambda r: r['columns'][1].update(red=2 ** 32), '.red 必须是')
        invalid('倍率权重×factor 溢出 u32 被拒', lambda r: r.update(factor=2 ** 31), '超过无符号 32 位上限')
        invalid('红层标准权重不连续被拒', lambda r: r['columns'][1].update(red=2), '红层标准位有缺口')
        invalid('蓝层标准权重不连续被拒', lambda r: r['columns'][6].update(blue=5), '蓝层标准位有缺口')
        invalid('directions 非对象被拒', lambda r: r.update(directions=[]), '必须是 North/South/East/West')
        invalid('方向表缺 South 被拒', lambda r: (r['directions'].pop('South'), None)[1], '缺少：South')
        invalid('方向表缺 West 被拒', lambda r: (r['directions'].pop('West'), None)[1], '缺少：West')
        invalid('方向表未知方向键被拒', lambda r: r['directions'].update(Up={'red': [0, 0], 'blue': [0, 0]}), '未知方向')
        invalid('方向表中英文别名重复键被拒', lambda r: r['directions'].update({'北': {'red': [0, 0], 'blue': [0, 1]}}), '重复给出方向 North')
        invalid('方向行非对象被拒', lambda r: r['directions'].__setitem__('East', [0, 0]), '必须是含 red/blue 位元组的对象')
        invalid('方向 red 位长不对被拒', lambda r: r['directions']['East']['red'].append(0), '必须是长度 2 的数组')
        invalid('方向 blue 缺字段被拒', lambda r: (r['directions']['East'].pop('blue'), None)[1], '必须是长度 2 的数组')
        invalid('方向位只能是0/1，拒绝2', lambda r: r['directions']['East']['red'].__setitem__(0, 2), '只能是整数 0 或 1')
        invalid('方向位拒绝布尔', lambda r: r['directions']['East']['blue'].__setitem__(0, True), '只能是整数 0 或 1')
        invalid('方向位拒绝字符串', lambda r: r['directions']['East']['red'].__setitem__(0, '1'), '只能是整数 0 或 1')
        invalid('两个方向四位码完全相同被拒', lambda r: r['directions']['East'].update(blue=[0, 1]), '完全相同，无法区分方向')
        invalid('max_tnt 负数被拒', lambda r: r.update(max_tnt=-1), 'max_tnt 必须是非负整数')
        invalid('max_tnt 布尔被拒', lambda r: r.update(max_tnt=True), 'max_tnt 必须是非负整数')
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_calc_without_cap_and_calc_only():
    print('[16] 弱加载解算绕过 MaxTNT、仅计算炮与旧标准行为')
    cfg = json.load(open(os.path.join(FIXTURES, '360FTL-ELEVATE.json'), encoding='utf-8'))
    acc_cfg = copy.deepcopy(cfg)
    std_cfg = copy.deepcopy(cfg)
    std_cfg['Mode'] = 'Standard'
    acc = Cannon('acc.json', {'name': 'Acc', 'calculator': acc_cfg, 'max_tnt': 1})
    std = Cannon('std.json', {'name': 'Std', 'calculator': std_cfg, 'max_tnt': 1})
    check('弱加载 Cannon 保留配置的 MaxTNT=1 作为参考值，不修改为0', acc.max_tnt == 1 and acc.is_accumulation)
    check('同配置 Mode=Standard 仍为普通炮', not std.is_accumulation and std.max_tnt == 1)
    kwargs = dict(max_ticks=10000, max_distance=50)
    acc_results = calc_core.calculate_tnt_amount(acc, 1000, -1000, 128, **kwargs)
    check('Accumulation 默认解算即使 MaxTNT=1 也返回超上限候选', len(acc_results) > 0
          and any(r.red > 1 or r.blue > 1 for r in acc_results), str([(r.red, r.blue) for r in acc_results]))
    check('绕过上限后结果仍与真实 360 配置一致（东 蓝2 红29）', len(acc_results) == 1
          and (acc_results[0].direction, acc_results[0].blue, acc_results[0].red) == ('East', 2, 29),
          str([(r.direction, r.blue, r.red, r.distance) for r in acc_results]))
    std_results = calc_core.calculate_tnt_amount(std, 1000, -1000, 128, **kwargs)
    check('Standard 仍按 MaxTNT=1 截断候选', all(r.red <= 1 and r.blue <= 1 for r in std_results), str([(r.red, r.blue) for r in std_results]))
    limited = calc_core.calculate_tnt_amount(acc, 1000, -1000, 128, max_tnt=1, **kwargs)
    check('调用方显式传入 max_tnt 时仍按显式上限约束', all(r.red <= 1 and r.blue <= 1 for r in limited), str([(r.red, r.blue) for r in limited]))

    # 弱加载纯 RS 配置没有内置兜底：即使模板与 360 相同，倍率改成别的值也仍须显式 weak_rom。
    unknown_cfg = copy.deepcopy(cfg)
    unknown_cfg['Multiplier'] = 640
    root, server = load_raw_config(unknown_cfg, 'unknown-weak.json')
    try:
        check('未标定的 Accumulation 模板仍可加载，不报加载失败', list(pc.cannons) == ['unknown-weak'] and pc.load_errors == [], str(pc.load_errors))
        c = pc.cannons['unknown-weak']
        check('未标定模板的炮 rom=None，仅保留解算能力', c.is_accumulation and c.rom is None and '实物 ROM 标定' in c.rom_missing_reason)
        src = FakeSource()
        server.run('!!pc list', src)
        check('list 明示仅计算、未配置弱加载 ROM', '仅计算·未配置弱加载 ROM' in src.text and '23柱' not in src.text, src.text)
        src = FakeSource()
        server.run('!!pc info unknown-weak', src)
        check('info 明示未配置 ROM 与原因', '仅弹道计算' in src.text and '仍可 !!pc calc 解算 TNT' in src.text and 'ROM 排布' not in src.text, src.text)
        src = FakeSource()
        server.run('!!pc rom unknown-weak 99999 0 East', src)
        check('未标定炮直接生成 ROM 清楚失败，不回退旧标准编码', src.text.startswith('生成 ROM 失败：') and '实物 ROM 标定' in src.text and '整串' not in src.text, src.text)
        src = FakeSource()
        server.run('!!pc calc unknown-weak 1000 128 -1000', src)
        check('未标定炮仍可计算弹道（倍率不影响物理）', 'East  蓝 2 红 29' in src.text and '共 1 条方案' in src.text, src.text)
        server.run('!!pc pick 1', src)
        check('未标定炮 pick 也明确回复生成 ROM 失败，而非崩溃', src.messages[-1].to_plain_text().startswith('生成 ROM 失败：') and '整串' not in src.messages[-1].to_plain_text(), src.messages[-1].to_plain_text())
    finally:
        shutil.rmtree(root, ignore_errors=True)

    root, server = load_fixtures('Lavandula-320FTL.json')
    try:
        check('Lavandula 无模板纯弱加载配置正常加载', list(pc.cannons) == ['Lavandula-320FTL'] and pc.load_errors == [], str(pc.load_errors))
        c = pc.cannons['Lavandula-320FTL']
        check('Lavandula 可仅计算，rom=None，MaxTNT=0 不导致加载失败', c.is_accumulation and c.rom is None and c.max_tnt == 0 and '未配置' not in c.mode)
        src = FakeSource()
        server.run('!!pc list', src)
        check('Lavandula list 标记仅计算', 'Lavandula-320FTL' in src.text and '仅计算·未配置弱加载 ROM' in src.text, src.text)
        src = FakeSource()
        server.run('!!pc info Lavandula-320FTL', src)
        check('Lavandula info 显示弱加载但 ROM 未配置，不伪造布局', '弱加载（Accumulation）' in src.text and 'ROM 状态  未配置（仅弹道计算）' in src.text and 'ROM 排布' not in src.text, src.text)
        src = FakeSource()
        server.run('!!pc rom Lavandula-320FTL 18 28 East', src)
        check('Lavandula 生成 ROM 明确提示缺失', src.text.startswith('生成 ROM 失败：') and '实物 ROM 标定' in src.text and '整串' not in src.text, src.text)
        src = FakeSource()
        server.run('!!pc calc Lavandula-320FTL 1000 128 -1000', src)
        check('Lavandula 真实配置可解算（东 蓝28 红18）', 'East  蓝 28 红 18' in src.text and '共 1 条方案' in src.text, src.text)
        server.run('!!pc pick 1', src)
        check('Lavandula 解算后 pick 仍明确无 ROM，不输出旧式位串', src.messages[-1].to_plain_text().startswith('生成 ROM 失败：') and '整串' not in src.messages[-1].to_plain_text(), src.messages[-1].to_plain_text())
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_example_explicit_wrapper():
    """examples/ 的 360 原始配置与炮定义组成自包含示例，可直接生成正确位串。"""
    root = tempfile.mkdtemp(prefix='pc_weak_example_')
    cdir = os.path.join(root, 'cannons')
    os.makedirs(cdir)
    try:
        for name in ('360FTL-ELEVATE.json', '360FTL-ELEVATE.cannon.json'):
            shutil.copy(os.path.join(ROOT, 'examples', name), os.path.join(cdir, name))
        server = FakeServer(root)
        pc.on_load(server, None)
        check('显式 weak_rom 示例可加载且引用配置不重复', list(pc.cannons) == ['360FTL-ELEVATE'] and pc.load_errors == [], str(pc.load_errors))
        c = pc.cannons['360FTL-ELEVATE']
        check('示例炮定义来源为显式 weak_rom', isinstance(c.rom, WeakLoadRom) and c.rom.provenance == '显式 weak_rom', str(c.rom.provenance))
        check('示例包含完整 23 柱/46 位与方向表', c.rom.column_count == 23 and c.rom.total_bits == 46 and c.rom.factor == 1360
              and c.rom.directions['West']['red'] == (1, 1) and c.rom.directions['East']['blue'] == (0, 0))
        res = rom.build(c.rom, 99999, 0, 'East')
        check('示例生成 360 东向位串：上层标准/方向/倍率闭合', res.upper_bits == '01110000111001001001001' and res.lower_bits == '0' * 23,
              res.upper_bits + ' ' + res.lower_bits)
        src = FakeSource()
        server.run('!!pc info 360FTL-ELEVATE', src)
        check('示例 info 标明显式来源与 1360 倍率', '显式 weak_rom' in src.text and '1360' in src.text and '696320' in src.text, src.text[:400])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_rom_direction_input():
    """手动方向只收 ASCII 英文全称；省略不默认补位；插件输出统一英文。"""
    root, server = load_360_example()
    mag_root = None
    try:
        src = FakeSource(server=server)
        server.run('!!pc rom 360FTL-ELEVATE 99999 0 East', src)
        expected = src.text
        check('显式英文 East 经命令链路生成弱加载 ROM', len(src.messages) == 1 and '弱加载' in expected and '整串' in expected, expected[:400])
        check('弱加载整串输出为英文方向且不含汉字方位', '方向 East' in expected and all(ch not in expected for ch in '东南西北'), expected[:500])
        check('弱加载整串与显式东向标定一致', expected.endswith(res_flat_for_99999()), expected[-100:])
        # 从实际注册到假服务器的指令树检查节点，而不是只看渲染结果。
        found = []
        def visit(node):
            if node.kind == 'greedy' and node.name == 'direction':
                found.append(node)
            for child in node.children:
                visit(child)
        visit(server.root)
        check('注册树中 direction 是唯一的 GreedyText 节点', len(found) == 1, str([(n.kind, n.name) for n in found]))
        for raw, canonical in (('east', 'East'), ('East', 'East'), ('WEST', 'West'), ('south', 'South'),
                               ('North', 'North'), (' west ', 'West'), ('East\t', 'East'),
                               ('  East ', 'East'), ('\u3000East', 'East'), ('East\u3000', 'East'),
                               ('NORTH', 'North'), ('South', 'South'), ('west', 'West')):
            src = FakeSource()
            pc.cmd_rom(src, '360FTL-ELEVATE', 99999, 0, raw)
            check('cmd_rom 接受英文全称（忽略大小写和首尾空白）：' + repr(raw),
                  len(src.messages) == 1 and '整串' in src.text and '方向只能是' not in src.text
                  and '方向 ' + canonical in src.text, src.text[:240])
        for raw in ('东', '西', '南', '北', ' 东', '东\u3000', 'dong', 'N', 'NorthEast', 'north west', '中', '','   ', '\t\u3000'):
            src = FakeSource()
            pc.cmd_rom(src, '360FTL-ELEVATE', 99999, 0, raw)
            needle = '手动生成 ROM 必须写方向：North / South / East / West' if not raw.strip() else '方向只能是 North / South / East / West（英文，不区分大小写）'
            check('cmd_rom 拒绝中文/拼音/缩写/空方向：' + repr(raw),
                  len(src.messages) == 1 and src.text.startswith(needle) and '整串' not in src.text
                  and res_flat_for_99999() not in src.text and src.messages[0].color == 'red', src.text)
        src = FakeSource()
        pc.cmd_rom(src, '360FTL-ELEVATE', 99999, 0, None)
        check('cmd_rom 的 None 方向不静默补位', len(src.messages) == 1 and src.text.startswith('手动生成 ROM 必须写方向：North / South / East / West') and '整串' not in src.text, src.text)
        src = FakeSource(server=server)
        server.run('!!pc rom 360FTL-ELEVATE 99999 0', src)
        check('省略方向只回红色提示，不生成 ROM 也不自动添加方向位',
              len(src.messages) == 1 and src.messages[0].color == 'red'
              and src.text == '手动生成 ROM 必须写方向：North / South / East / West'
              and all(ch not in src.text for ch in '东南西北'), src.text)
        # 强加载手动 ROM 同样必须显式给方向；另装 examples 的 Magnolia，不同方向得到不同位串。
        mag_root = tempfile.mkdtemp(prefix='pc_strong_mag_')
        mdir = os.path.join(mag_root, 'cannons')
        os.makedirs(mdir)
        for name in ('Magnolia-640FTL.json', 'Magnolia-640FTL.cannon.json'):
            shutil.copy(os.path.join(ROOT, 'examples', name), mdir)
        mag_server = FakeServer(mag_root)
        pc.on_load(mag_server, None)
        src_e = FakeSource(server=mag_server)
        mag_server.run('!!pc rom magnolia 0 21 East', src_e)
        src_n = FakeSource(server=mag_server)
        mag_server.run('!!pc rom magnolia 0 21 North', src_n)
        check('强加载英文 East/North 均可生成且输出英文方向、无汉字方位',
              '东' not in src_e.text and '北' not in src_n.text and 'East' in src_e.text and 'North' in src_n.text,
              src_e.text + '\n---\n' + src_n.text)
        clicks_e = find_clicks(src_e.messages[0])
        clicks_n = find_clicks(src_n.messages[0])
        check('强加载 East 与 North 的整串不同，方向位随显式选择变化',
              len(clicks_e) == 1 and len(clicks_n) == 1 and clicks_e[0][1] != clicks_n[0][1]
              and len(clicks_e[0][1]) == len(clicks_n[0][1]) == 24, str((clicks_e, clicks_n)))
        src_m = FakeSource(server=mag_server)
        mag_server.run('!!pc rom magnolia 0 21', src_m)
        check('强加载省略方向不再沿用默认红角反推 East',
              len(src_m.messages) == 1 and src_m.messages[0].color == 'red'
              and src_m.text == '手动生成 ROM 必须写方向：North / South / East / West'
              and '打角器' not in src_m.text and len(find_clicks(src_m.messages[0])) == 0, src_m.text)
        src_c = FakeSource(server=mag_server)
        mag_server.run('!!pc calc magnolia 1000 128 -1000', src_c)
        check('弹道解算显示英文方向、无汉字方位', 'East  蓝 21 红 0' in src_c.text and 'North' in src_c.text and all(ch not in src_c.text for ch in '东南西北'), src_c.text)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        if mag_root is not None:
            shutil.rmtree(mag_root, ignore_errors=True)


def test_weak_load():
    test_help_page()
    test_example_explicit_wrapper()
    test_360_fixture()
    test_360_encoding()
    test_custom_and_validation()
    test_calc_without_cap_and_calc_only()
    test_rom_direction_input()


if __name__ == '__main__':
    test_weak_load()
    print('\n弱加载与帮助页测试全部通过')
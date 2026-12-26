"""端到端测试：用假 server 跑完整命令链路。

不依赖真实 MCDR / MC 服务端，改逻辑后直接 python tests/test_plugin.py。
"""

import json
import logging
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'stub'))
sys.path.insert(0, os.path.join(HERE, '..', 'src'))

from mcdreforged.api.all import RTextBase, walk  # noqa: E402

import pearl_calculator_mcdr  # noqa: E402
from pearl_calculator_mcdr import rom  # noqa: E402
from pearl_calculator_mcdr.cannon_data import load_cannons  # noqa: E402


class FakeSource:
    def __init__(self, player='Alice', perm=4, server=None):
        self.player = player
        self.perm = perm
        self.server = server
        self.messages = []

    def get_server(self):
        # 真实 MCDR 的 CommandSource.get_server() 返回只读 ServerInterface，
        # 没有 get_data_folder()。这里故意给个空壳，防止再写出依赖它的代码。
        return _ReadOnlyServerInterface()

    def reply(self, msg):
        self.messages.append(msg if isinstance(msg, RTextBase) else str(msg))

    def has_permission(self, level):
        return self.perm >= level

    @property
    def text(self):
        return '\n'.join(m.to_plain_text() for m in self.messages)


class _ReadOnlyServerInterface:
    """模拟 mcdreforged.api.types.ServerInterface：只有少数只读方法。"""

    def is_server_running(self):
        return True


class FakeServer:
    def __init__(self, data_folder):
        self.data_folder = data_folder
        self.root = None
        self.logger = logging.getLogger('fake')
        self.help = []

    def register_command(self, node):
        self.root = node

    def get_data_folder(self):
        return self.data_folder

    def load_config_simple(self, file_name='config.json', target_class=None, **kw):
        return target_class()

    def save_config_simple(self, obj, file_name='config.json'):
        pass

    def register_help_message(self, prefix, msg, permission=None):
        self.help.append((prefix, msg))

    def run(self, line, source):
        tokens = line.split()
        assert tokens[0] == '!!pc', tokens
        return walk(self.root, tokens[1:], {}, source)


def setup():
    tmp = tempfile.mkdtemp(prefix='pc_test_')
    cdir = os.path.join(tmp, 'cannons')
    os.makedirs(cdir)
    src_dir = os.path.join(HERE, '..', 'examples')
    for f in ('Magnolia-640FTL.json', 'Magnolia-640FTL.cannon.json'):
        shutil.copy(os.path.join(src_dir, f), cdir)
    server = FakeServer(tmp)
    pearl_calculator_mcdr.on_load(server, None)
    return server, tmp


def check(name, cond, detail=''):
    print(('  PASS  ' if cond else '  FAIL  ') + name + ('' if cond else '   ' + detail))
    if not cond:
        raise AssertionError(name)


def test_embedded_bit_template():
    """内嵌 Bit 模板（有序对称 ROM）的自动加载与显式 rom 优先级。"""
    fixture = os.path.join(HERE, 'fixtures', 'test.json')
    with open(fixture, encoding='utf-8') as f:
        base_cfg = json.load(f)

    root = tempfile.mkdtemp(prefix='pc_embedded_')
    try:
        cdir = os.path.join(root, 'data', 'cannons')
        os.makedirs(cdir)
        shutil.copy(fixture, os.path.join(cdir, 'test.json'))
        server = FakeServer(os.path.join(root, 'data'))
        pearl_calculator_mcdr.on_load(server, None)
        check('纯计算器配置可直接加载为炮 test', list(pearl_calculator_mcdr.cannons) == ['test'],
              str(list(pearl_calculator_mcdr.cannons)))
        check('加载无报错', pearl_calculator_mcdr.load_errors == [], str(pearl_calculator_mcdr.load_errors))
        c = pearl_calculator_mcdr.cannons['test']
        check('自动推导标记', c.rom.derived_from_bit_template is True)
        check('默认蓝组在左：blue/angle/red', c.rom.layout == ['blue', 'angle', 'red'], str(c.rom.layout))
        check('蓝组挡位为 RedValues 的逆序',
              c.rom.blue_values == [1, 2, 3, 4, 5, 10, 20, 40, 60, 100, 120, 320, 640],
              str(c.rom.blue_values))
        check('红组挡位保持 RedValues 顺序',
              c.rom.red_values == [640, 320, 120, 100, 60, 40, 20, 10, 5, 4, 3, 2, 1],
              str(c.rom.red_values))
        check('DirectionMasks 原样成为打角器映射',
              c.rom.angle == {'10': 'West', '11': 'South', '00': 'North', '01': 'East'}, str(c.rom.angle))
        check('总长 13+2+13=28 位', c.rom.total_bits == 28, str(c.rom.total_bits))

        src_info = FakeSource()
        server.run('!!pc info test', src_info)
        check('info 显示 28 位与自动推导来源',
              '蓝13位+角2位+红13位=28位' in src_info.text and '内嵌 Bit 模板' in src_info.text, src_info.text)

        src_rom = FakeSource()
        server.run('!!pc rom test 0 1 East', src_rom)
        # 聊天栏显示的是分段串（段间空格）；整串 28 位
        expected = '1' + '0' * 12 + ' 01 ' + '0' * 13
        check('ROM 位串按 蓝(左→中)+角+红(中→右) 拼装', expected in src_rom.text, src_rom.text)

        # 用独立的玩家，避免命中前一个测试留下的 Magnolia 会话
        src_calc = FakeSource(player='Bob')
        # 这份配置没有显式 max_distance，使用插件默认的 50 格上限
        server.run('!!pc calc test 20 114 -20', src_calc)
        sess = pearl_calculator_mcdr._sessions.get('Bob')
        check('test 配置可直接解算', sess is not None and sess.cannon.name == 'test' and len(sess.results) > 0, src_calc.text)
        src_pick = FakeSource(player='Bob')
        server.run('!!pc pick 1', src_pick)
        check('test 选中方案输出 28 位 ROM', 'ROM ' in src_pick.text and '(28 位)' in src_pick.text, src_pick.text)

        # 炮定义省略 rom：回退到计算器配置内嵌的 Bit 模板；被引用的 test.json 不重复加载
        wrapper = os.path.join(cdir, 'wrapped.cannon.json')
        with open(wrapper, 'w', encoding='utf-8') as f:
            json.dump({'name': 'wrapped', 'calculator': 'test.json'}, f, ensure_ascii=False, indent=2)
        cannons, errs = load_cannons(cdir)
        check('省略 rom 的炮定义回退内嵌模板且不重复加载',
              list(cannons) == ['wrapped'] and not errs, str((list(cannons), errs)))
        check('回退得到的还是 28 位', cannons['wrapped'].rom.total_bits == 28)

        # 炮定义显式给了 rom：必须覆盖内嵌模板
        explicit = {
            'name': 'wrapped', 'calculator': 'test.json',
            'rom': {
                'layout': ['red', 'angle', 'blue'],
                'red': [5, 9], 'blue': [7],
                'angle': {'00': 'North', '01': 'East', '10': 'South', '11': 'West'},
            },
        }
        with open(wrapper, 'w', encoding='utf-8') as f:
            json.dump(explicit, f, ensure_ascii=False, indent=2)
        cannons, errs = load_cannons(cdir)
        rom_explicit = cannons['wrapped'].rom if 'wrapped' in cannons else None
        check('显式 rom 优先于内嵌模板',
              not errs and rom_explicit is not None and rom_explicit.derived_from_bit_template is False
              and rom_explicit.layout == ['red', 'angle', 'blue']
              and rom_explicit.red_values == [5, 9] and rom_explicit.blue_values == [7]
              and rom_explicit.total_bits == 5, str(errs))
    finally:
        shutil.rmtree(root, ignore_errors=True)

    # IsRedArrowCenter=true：红组在左，红 = reversed(RedValues)，蓝 = RedValues
    swap_dir = tempfile.mkdtemp(prefix='pc_swap_')
    try:
        swap_cfg = dict(base_cfg)
        swap_cfg['IsRedArrowCenter'] = True
        with open(os.path.join(swap_dir, 'swap.json'), 'w', encoding='utf-8') as f:
            json.dump(swap_cfg, f, ensure_ascii=False, indent=2)
        cannons, errs = load_cannons(swap_dir)
        check('swap=true 可加载', list(cannons) == ['swap'] and not errs, str(errs))
        sc = cannons['swap']
        check('swap=true 排布 red/angle/blue',
              sc.rom.layout == ['red', 'angle', 'blue'], str(sc.rom.layout))
        check('swap=true：红组为 RedValues 逆序，蓝组保持原序',
              sc.rom.red_values == [1, 2, 3, 4, 5, 10, 20, 40, 60, 100, 120, 320, 640]
              and sc.rom.blue_values == [640, 320, 120, 100, 60, 40, 20, 10, 5, 4, 3, 2, 1],
              str((sc.rom.red_values, sc.rom.blue_values)))
        res = rom.build(sc.rom, red=1, blue=0, direction='West')
        check('swap=true 红 1 是最左位，West 为 10',
              res.flat == '1' + '0' * 12 + '10' + '0' * 13, res.flat)
    finally:
        shutil.rmtree(swap_dir, ignore_errors=True)

    def load_single(name, cfg):
        d = tempfile.mkdtemp(prefix='pc_bad_')
        try:
            with open(os.path.join(d, name), 'w', encoding='utf-8') as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            return load_cannons(d)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    bad = dict(base_cfg)
    bad.pop('SideMode')
    cs, errs = load_single('bad.json', bad)
    check('模板缺字段时明确报错', not cs and len(errs) == 1 and 'SideMode' in errs[0] and '不完整' in errs[0],
          str(errs))

    bad = dict(base_cfg)
    bad['SideMode'] = 12
    cs, errs = load_single('bad.json', bad)
    check('SideMode 与 RedValues 数量不符时明确报错',
          not cs and len(errs) == 1 and '两者必须一致' in errs[0], str(errs))

    bad = dict(base_cfg)
    bad['DirectionMasks'] = {k: v for k, v in base_cfg['DirectionMasks'].items() if k != '11'}
    cs, errs = load_single('bad.json', bad)
    check('DirectionMasks 缺项时明确报错', not cs and len(errs) == 1 and '恰好给全' in errs[0], str(errs))

    bad = dict(base_cfg)
    bad['IsRedArrowCenter'] = 'yes'
    cs, errs = load_single('bad.json', bad)
    check('IsRedArrowCenter 非布尔时明确报错', not cs and len(errs) == 1 and '必须是 true/false' in errs[0],
          str(errs))

    plain = {k: v for k, v in base_cfg.items()
             if k not in ('SideMode', 'RedValues', 'DirectionMasks', 'IsRedArrowCenter')}
    cs, errs = load_single('plain.json', plain)
    check('无模板的纯计算器配置不再静默跳过',
          not cs and len(errs) == 1 and '未加载' in errs[0] and '内嵌 Bit 模板' in errs[0], str(errs))

    wrap_dir = tempfile.mkdtemp(prefix='pc_nowrap_')
    try:
        with open(os.path.join(wrap_dir, 'bare.json'), 'w', encoding='utf-8') as f:
            json.dump(plain, f, ensure_ascii=False, indent=2)
        with open(os.path.join(wrap_dir, 'wrapped.cannon.json'), 'w', encoding='utf-8') as f:
            json.dump({'name': 'plainwrap', 'calculator': 'bare.json'}, f, ensure_ascii=False, indent=2)
        cs, errs = load_cannons(wrap_dir)
        check('省略 rom 且配置无模板时只报炮定义的错并说明原因',
              not cs and len(errs) == 1 and 'wrapped.cannon.json' in errs[0]
              and '炮定义省略了 rom' in errs[0] and 'SideMode' in errs[0], str(errs))
    finally:
        shutil.rmtree(wrap_dir, ignore_errors=True)


def main():
    server, tmp = setup()

    print('[1] 加载')
    check('加载出 1 门炮', len(pearl_calculator_mcdr.cannons) == 1, str(pearl_calculator_mcdr.cannons.keys()))
    c = pearl_calculator_mcdr.cannons['Magnolia-640FTL']
    check('ROM 24 位', c.rom.total_bits == 24, str(c.rom.total_bits))
    check('珍珠坐标 -18/-6', (c.pearl_x, c.pearl_z) == (-18, -6))

    print('[2] 解算（y 截面）')
    src = FakeSource()
    server.run('!!pc calc magnolia 1000 128 -1000', src)
    sess = pearl_calculator_mcdr._sessions['Alice']
    check('4 条方案', len(sess.results) == 4, str(len(sess.results)))
    r0 = sess.results[0]
    check('第一条 东/蓝21/红0', (r0.direction, r0.blue, r0.red) == ('East', 21, 0),
          str((r0.direction, r0.blue, r0.red)))
    print('    -> 偏差 %.3f  tick %d' % (r0.distance, r0.tick))

    print('[3] 选方案出 ROM')
    src2 = FakeSource()
    pearl_calculator_mcdr._sessions['Alice'] = sess
    server.run('!!pc pick 1', src2)
    text = src2.text
    print('    ' + text.replace('\n', '\n    '))
    check('蓝位串 01000100000', '01000100000' in text, text)
    check('角 10', '打角器 10' in text, text)
    check('24 位', '(24 位)' in text, text)
    check('蓝分解 20+1', '21 = 20+1' in text, text)

    print('[4] 手动 rom 命令')
    src3 = FakeSource()
    server.run('!!pc rom magnolia 0 21 East', src3)
    check('与 pick 结果一致', '01000100000' in src3.text, src3.text)

    print('[5] 地面落点模式')
    src4 = FakeSource()
    server.run('!!pc calc magnolia 1000 -1000', src4)
    check('有结果', len(pearl_calculator_mcdr._sessions['Alice'].results) > 0)

    print('[6] 错误输入')
    src5 = FakeSource()
    server.run('!!pc calc magnolia 1000', src5)
    check('提示坐标个数', '坐标要写 2 个' in src5.text, src5.text)

    src6 = FakeSource()
    server.run('!!pc calc nope 1 2 3', src6)
    check('提示炮不存在', '没有这门炮' in src6.text, src6.text)

    src7 = FakeSource()
    server.run('!!pc rom magnolia 0 9999', src7)
    check('缺方向先报错且不生成 ROM', '必须写方向' in src7.text and '(24 位)' not in src7.text and '打角器' not in src7.text and '蓝组' not in src7.text, src7.text)
    src7b = FakeSource()
    server.run('!!pc rom magnolia 0 9999 East', src7b)
    check('凑不出来要报错', '凑不出来' in src7b.text, src7b.text)

    print('[7] 列表/详情')
    src8 = FakeSource()
    server.run('!!pc list', src8)
    check('列表含炮名', 'Magnolia-640FTL' in src8.text)
    src9 = FakeSource()
    server.run('!!pc info mag', src9)
    check('详情含 ROM 排布', '蓝11位' in src9.text, src9.text)

    print('[8] 权限')
    src10 = FakeSource(perm=0, server=server)
    server.run('!!pc reload', src10)
    check('低权限不能 reload', '已加载' not in src10.text)
    # 回归：reload 曾经走 src.get_server()，拿到的是只读 ServerInterface，
    # 直接 AttributeError: no attribute 'get_data_folder'（线上就是这么炸的）
    src11 = FakeSource(perm=3, server=server)
    try:
        server.run('!!pc reload', src11)
        ok, detail = ('已加载 1 门炮' in src11.text), src11.text
    except AttributeError as e:
        ok, detail = False, 'AttributeError: {}'.format(e)
    check('高权限能 reload', ok, detail)

    print('[9] ROM 拆解边界')
    check('21 -> 20+1', rom.decompose(21, [320, 1, 10, 640, 2, 20, 3, 4, 40, 80, 160]) is not None)
    check('凑不出 -> None', rom.decompose(6, [4, 3]) is None)
    check('7 = 4+3', rom.decompose(7, [4, 3]) == [0, 1])
    check('0 -> 空', rom.decompose(0, [4, 3]) == [])

    print('[10] 元数据与 1.0 旧目录迁移')
    meta = json.load(open(os.path.join(HERE, '..', 'src', 'mcdreforged.plugin.json'), encoding='utf-8'))
    check('插件 id 为 pearl_calculator_mcdr', meta['id'] == 'pearl_calculator_mcdr', meta['id'])
    check('元数据版本与代码一致', meta['version'] == pearl_calculator_mcdr.PLUGIN_VERSION,
          '%s vs %s' % (meta['version'], pearl_calculator_mcdr.PLUGIN_VERSION))
    # 回归：MCDR 2.15.7 的 Metadata 只允许 name 是 str，写成语言字典会在加载阶段抛 TypeError
    check('元数据 name 是字符串', isinstance(meta.get('name'), str), repr(meta.get('name')))
    desc_ok = isinstance(meta.get('description'), str) or (
        isinstance(meta.get('description'), dict)
        and all(isinstance(k, str) and isinstance(v, str) for k, v in meta['description'].items()))
    check('元数据 description 类型合法', desc_ok, repr(meta.get('description')))
    check('元数据 author 是非空字符串列表', isinstance(meta.get('author'), list) and len(meta['author']) > 0
          and all(isinstance(a, str) for a in meta['author']), repr(meta.get('author')))

    # 模拟 1.0.x 的老服：数据目录是 config/pearl_calculator_mcdr，旧目录 config/pearl_cannon/cannons 有文件
    root = tempfile.mkdtemp(prefix='pc_migrate_')
    old_dir = os.path.join(root, 'config', 'pearl_cannon', 'cannons')
    os.makedirs(old_dir)
    new_data = os.path.join(root, 'config', pearl_calculator_mcdr.PLUGIN_ID)
    os.makedirs(new_data)
    for f in ('Magnolia-640FTL.json', 'Magnolia-640FTL.cannon.json'):
        shutil.copy(os.path.join(HERE, '..', 'examples', f), old_dir)
    mig_server = FakeServer(new_data)
    pearl_calculator_mcdr.on_load(mig_server, None)
    check('旧目录的炮被自动复制过来', len(pearl_calculator_mcdr.cannons) == 1,
          str(list(pearl_calculator_mcdr.cannons)))
    check('旧文件仍在原地', len(os.listdir(old_dir)) == 2)
    shutil.rmtree(root, ignore_errors=True)
    # 恢复成测试用的状态，避免污染后续
    server, tmp2 = setup()
    shutil.rmtree(tmp, ignore_errors=True)
    tmp = tmp2

    shutil.rmtree(tmp, ignore_errors=True)

    print('[11] 内嵌有序对称 ROM 直接加载')
    test_embedded_bit_template()

    print('[12] 弱加载 Accumulation（含帮助页）')
    from test_weak_load import test_weak_load
    test_weak_load()

    print('\n全部通过')


if __name__ == '__main__':
    main()

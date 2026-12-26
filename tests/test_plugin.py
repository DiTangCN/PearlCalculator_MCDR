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
    server.run('!!pc rom magnolia 0 21 东', src3)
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
    check('凑不出来要报错', '凑不出来' in src7.text, src7.text)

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
    print('\n全部通过')


if __name__ == '__main__':
    main()

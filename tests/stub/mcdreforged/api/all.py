"""最小 MCDR API 替身，只为在本地跑通命令链路。

只实现插件实际用到的那部分：命令树 + 文本 + 配置。
真实 MCDR 里这些行为由 mcdreforged 包提供，这里不追求 100% 等价，
只保证"参数解析、权限、文本拼接"这三件事和线上一致到能测出 bug。
"""

from __future__ import annotations


# ---------------------------------------------------------------------------
# 文本
# ---------------------------------------------------------------------------
class RColor:
    black = 'black'
    dark_blue = 'dark_blue'
    dark_green = 'dark_green'
    dark_aqua = 'dark_aqua'
    dark_red = 'dark_red'
    dark_purple = 'dark_purple'
    gold = 'gold'
    gray = 'gray'
    dark_gray = 'dark_gray'
    blue = 'blue'
    green = 'green'
    aqua = 'aqua'
    red = 'red'
    light_purple = 'light_purple'
    yellow = 'yellow'
    white = 'white'


class RAction:
    run_command = 'run_command'
    suggest_command = 'suggest_command'
    open_url = 'open_url'


class RTextBase:
    def __init__(self):
        self._plain = ''

    def to_plain_text(self) -> str:
        return self._plain

    def __str__(self) -> str:
        return self._plain


class RText(RTextBase):
    def __init__(self, text='', color=None):
        super().__init__()
        self.text = text if isinstance(text, RTextBase) else str(text)
        self.color = color
        self.click = None
        self.hover = None
        self._plain = str(self.text)

    def set_click_event(self, action, value):
        self.click = (action, value)
        return self

    def set_hover_text(self, text):
        self.hover = str(text)
        return self

    def c(self, action, value):
        return self.set_click_event(action, value)

    def h(self, text):
        return self.set_hover_text(text)


class RTextList(RTextBase):
    def __init__(self, *args):
        super().__init__()
        self.children = []
        for a in args:
            self.append(a)

    def append(self, item):
        self.children.append(item if isinstance(item, RTextBase) else RText(item))
        return self

    @property
    def _plain(self):
        return ''.join(c.to_plain_text() for c in self.children)

    @_plain.setter
    def _plain(self, v):
        pass


# ---------------------------------------------------------------------------
# 命令树
# ---------------------------------------------------------------------------
class _Node:
    def __init__(self, kind, name=None):
        self.kind = kind
        self.name = name
        self.children = []
        self.handler = None
        self.pred = None

    def then(self, child):
        # 真实 MCDR 的 then() 返回 self（可以连续挂兄弟节点），这里必须一致
        self.children.append(child)
        return self

    def runs(self, func):
        import inspect
        try:
            argc = len([
                p for p in inspect.signature(func).parameters.values()
                if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
            ])
        except (TypeError, ValueError):
            argc = 2
        func._pc_argc = 1 if argc <= 1 else 2
        self.handler = func
        return self

    def requires(self, pred):
        self.pred = pred
        return self


def Literal(name):
    return _Node('literal', name)


def Text(name):
    return _Node('text', name)


def GreedyText(name):
    return _Node('greedy', name)


def QuotableText(name):
    return _Node('text', name)


def Integer(name):
    return _Node('int', name)


def Float(name):
    return _Node('float', name)


def _match(node, token):
    if node.kind == 'literal':
        return True if node.name == token else None
    if node.kind == 'text':
        # 用户服务器实测：部分 MCDR 环境的普通 Text 会把中文当作紧邻的非法数据，
        # 错误停在解析阶段、根本进不了插件回调。这里刻意复现这种较严的环境。
        # 实测 MCDR 2.15.7 能接受中文 Text，所以两种环境的差异要靠节点类型回归锁住。
        if any(ord(ch) > 127 for ch in token):
            return None
        return token
    if node.kind == 'int':
        try:
            return int(token)
        except ValueError:
            return None
    if node.kind == 'float':
        try:
            return float(token)
        except ValueError:
            return None
    return None


def walk(node, tokens, ctx, source):
    if node.pred is not None and not node.pred(source):
        return False
    if not tokens:
        if node.handler is not None:
            # 真实 MCDR 会按函数签名决定传几个参数（1 个=只给 source）
            if getattr(node.handler, '_pc_argc', 2) == 1:
                node.handler(source)
            else:
                node.handler(source, dict(ctx))
            return True
        return False

    for child in node.children:
        if child.kind == 'greedy':
            new_ctx = dict(ctx)
            new_ctx[child.name] = ' '.join(tokens)
            if walk(child, [], new_ctx, source):
                return True
            continue
        value = _match(child, tokens[0])
        if value is None:
            continue
        new_ctx = dict(ctx)
        if child.name:
            new_ctx[child.name] = value
        if walk(child, tokens[1:], new_ctx, source):
            return True
    return False


# ---------------------------------------------------------------------------
# 其它
# ---------------------------------------------------------------------------
class Serializable:
    def serialize(self):
        return dict(self.__dict__)

    @classmethod
    def deserialize(cls, data):
        obj = cls()
        for k, v in (data or {}).items():
            if hasattr(obj, k):
                setattr(obj, k, v)
        return obj


def new_thread(name=None):
    def deco(func):
        func.__thread_name__ = name
        return func
    return deco


class CommandSource:
    player = None

    def reply(self, msg):
        raise NotImplementedError

    def has_permission(self, level):
        return False


class PluginServerInterface:
    pass


__all__ = [
    'RColor', 'RAction', 'RText', 'RTextList', 'RTextBase',
    'Literal', 'Text', 'GreedyText', 'QuotableText', 'Integer', 'Float',
    'Serializable', 'new_thread', 'CommandSource', 'PluginServerInterface',
    'walk',
]

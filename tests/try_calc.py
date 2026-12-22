"""单独跑一次解算，看数值（不经过 MCDR）。

用法：
    python tests/try_calc.py                      # 用 examples/ 里的 Magnolia 算默认目标
    python tests/try_calc.py 1000 128 -1000       # 指定 x y z（3 个数 = y 截面）
    python tests/try_calc.py 1000 -1000           # 2 个数 = 地面模式
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
# 导入包的子模块会先执行 pearl_calculator_mcdr/__init__.py（里面有 MCDR import），
# 所以独立跑计算要把测试桩放进 sys.path，让 mcdreforged 能解析到替身。
sys.path.insert(0, os.path.join(HERE, 'stub'))
sys.path.insert(0, os.path.join(ROOT, 'src'))

from pearl_calculator_mcdr.calc_core import (  # noqa: E402
    calculate_tnt_amount, tnt_motion,
)
from pearl_calculator_mcdr.cannon_data import load_cannons  # noqa: E402


def main():
    cannons, errs = load_cannons(os.path.join(ROOT, 'examples'))
    for e in errs:
        print('加载警告:', e)
    cannon = next(iter(cannons.values()))

    nums = [float(a) for a in sys.argv[1:]]
    if len(nums) == 3:
        x, y, z = nums
    elif len(nums) == 2:
        x, z = nums
        y = None
    else:
        x, y, z = 1000.0, 128.0, -1000.0

    print('炮:', cannon.name, ' 目标:', (x, y, z), ' 模式:', 'y 截面' if y is not None else '地面')
    # 顺手看一眼四角冲量向量，排查配置时有用
    for name in ("NorthWest", "NorthEast", "SouthWest", "SouthEast"):
        print('  %-9s %s' % (name, tnt_motion(cannon.pearl_position, cannon.corner(name))))

    t0 = time.time()
    results = calculate_tnt_amount(cannon, x, z, y)
    print('耗时 %.3fs，%d 条结果' % (time.time() - t0, len(results)))
    for r in results[:12]:
        print('  dist=%7.3f t=%5d red=%3d blue=%3d %-5s end=(%.2f, %.2f, %.2f) yaw=%.2f pitch=%.2f' % (
            r.distance, r.tick, r.red, r.blue, r.direction,
            r.end_pos.x + cannon.pearl_x, r.end_pos.y, r.end_pos.z + cannon.pearl_z,
            r.yaw, r.pitch))


if __name__ == '__main__':
    main()

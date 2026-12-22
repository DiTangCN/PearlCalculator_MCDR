"""打包成 .mcdr（zip 结构：mcdreforged.plugin.json + pearl_calculator_mcdr/）。

不用 zip 命令，避免 Windows 上没装 zip 就打包失败。
"""

import json
import os
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'src')
DIST = os.path.join(HERE, 'dist')


def main():
    with open(os.path.join(SRC, 'mcdreforged.plugin.json'), encoding='utf-8') as f:
        meta = json.load(f)
    os.makedirs(DIST, exist_ok=True)
    out = os.path.join(DIST, '{}-{}.mcdr'.format(meta['id'], meta['version']))

    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        z.write(os.path.join(SRC, 'mcdreforged.plugin.json'), 'mcdreforged.plugin.json')
        pkg = os.path.join(SRC, meta['id'])
        for root, _, files in os.walk(pkg):
            for name in files:
                if name.endswith('.pyc'):
                    continue
                full = os.path.join(root, name)
                rel = os.path.relpath(full, SRC).replace(os.sep, '/')
                z.write(full, rel)

    print('built', out, os.path.getsize(out), 'bytes')
    with zipfile.ZipFile(out) as z:
        for n in z.namelist():
            print('  ', n)


if __name__ == '__main__':
    main()

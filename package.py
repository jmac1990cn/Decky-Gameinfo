#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 Decky 插件安装包。

zip 根目录、plugin.json 中的 name、后端数据目录统一为 decky-GameInfo；
新用户下载后解压到 ~/homebrew/plugins/decky-GameInfo/ 即可直接使用。
"""
import json
import os
import zipfile

BASE = os.path.dirname(os.path.abspath(__file__))
PARENT = os.path.dirname(BASE)

with open(os.path.join(BASE, "package.json"), encoding="utf-8") as f:
    VERSION = json.load(f)["version"]

OUT = os.path.join(PARENT, "decky-GameInfo-%s.zip" % VERSION)
# Decky 插件标识：与 plugin.json name、main.py DATA_DIR_NAME 保持一致
ROOT = "decky-GameInfo"

FILES = [
    "plugin.json",
    "package.json",
    "main.py",
    "dist/index.js",
    "db/xgp.json",
    "db/epic_free.json",
    "README.md",
]


def main():
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in FILES:
            path = os.path.join(BASE, rel)
            if not os.path.isfile(path):
                raise SystemExit("missing file: " + rel)
            z.write(path, os.path.join(ROOT, rel))
    with zipfile.ZipFile(OUT) as z:
        bad = z.testzip()
        if bad:
            raise SystemExit("CRC error: " + bad)
        print("OK:", OUT, os.path.getsize(OUT), "bytes,", len(z.namelist()), "files")
        for name in z.namelist():
            print(" ", name)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 hakoshiro
"""
setup_env.py - step2dxf を動かすための環境を、このフォルダの .venv に作る

Windowsでは step2dxf.bat から初回だけ自動で呼ばれる。手動で使うときは
    python setup_env.py

CADライブラリ(cadquery-ocp-novtk)は、64bit版の Python 3.10 〜 3.14 用しか配布されて
いない。今のPythonが対象外なら、PCに入っている別のPythonを探し、なければ対応する
Pythonを .venv 専用に取得する(PCに入っているPythonは変更しない)。
"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
VENV = os.path.join(HERE, ".venv")
TOOL = os.path.join(HERE, ".uv")
MARK = os.path.join(VENV, "step2dxf-ready.txt")
WINDOWS = os.name == "nt"
PACKAGES = ["cadquery-ocp-novtk>=7.9,<9", "ezdxf>=1.3,<2"]
VERSIONS = [(3, 13), (3, 12), (3, 14), (3, 11), (3, 10)]
PROBE = ("import sys, sysconfig, tkinter, venv; "
         "print('%d.%d|%d|%s' % (sys.version_info[0], sys.version_info[1], "
         "sys.maxsize > 2 ** 32, sysconfig.get_platform()))")


def say(text=""):
    try:
        print(text, flush=True)
    except UnicodeEncodeError:
        print(text.encode("ascii", "replace").decode(), flush=True)


def probe(command):
    """そのPythonが使えるなら (バージョン, 使えない理由) を返す。起動しなければ None"""
    try:
        out = subprocess.run(command + ["-c", PROBE], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             timeout=300)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode:
        return None
    version, is64, platform = out.stdout.decode("ascii", "replace").strip().split("|")
    number = tuple(int(v) for v in version.split("."))
    if number not in VERSIONS:
        return version, "バージョンが対象外 (3.10 〜 3.14 が必要)"
    if is64 != "1":
        return version, "32bit版 (64bit版が必要)"
    if platform == "win-arm64":
        return version, "ARM版 (x64版が必要)"
    return version, None


def find_python():
    candidates = [[sys.executable]]
    for major, minor in VERSIONS:
        if WINDOWS and shutil.which("py"):
            candidates.append(["py", "-%d.%d" % (major, minor)])
        elif not WINDOWS and shutil.which("python%d.%d" % (major, minor)):
            candidates.append(["python%d.%d" % (major, minor)])
    for command in candidates:
        found = probe(command)
        name = " ".join(command)
        if found is None:
            if command == candidates[0]:
                say("  %s : tkinter か venv が使えません" % name)
            continue
        say("  %s : Python %s %s" % (name, found[0], found[1] or "→ これを使います"))
        if found[1] is None:
            return command
    return None


def run(command):
    say("> " + " ".join(command))
    return subprocess.call(command) == 0


def venv_python():
    return os.path.join(VENV, "Scripts", "python.exe") if WINDOWS else os.path.join(VENV, "bin", "python")


def make_with_uv():
    """対応するPythonがPCにないとき: uv を使って .venv 専用のPythonを取得する"""
    say("対応するPythonが見つからないので、専用のPythonを取得します。")
    if not run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--upgrade",
                "--target", TOOL, "uv"]):
        return False
    uv = os.path.join(TOOL, "bin", "uv.exe" if WINDOWS else "uv")
    request = "cpython-3.13-windows-x86_64-none" if WINDOWS else "3.13"
    return run([uv, "venv", "--seed", "--python", request, VENV])


def main():
    say("step2dxf の準備をします。初回だけ、数分かかることがあります。")
    say()
    if os.path.isdir(VENV):
        shutil.rmtree(VENV, ignore_errors=True)
    say("[1/3] Pythonを探しています")
    python = find_python()
    say("[2/3] 専用の環境を作っています")
    ok = run(python + ["-m", "venv", VENV]) if python else make_with_uv()
    if ok:
        say("[3/3] ライブラリを入れています(約80MB)")
        ok = run([venv_python(), "-m", "pip", "install", "--disable-pip-version-check",
                  "--only-binary", ":all:"] + PACKAGES)
    if ok:
        ok = subprocess.call([venv_python(), "-c", "import step2dxf, tkinter"], cwd=HERE) == 0
    say()
    if not ok:
        say("準備できませんでした。次を確認してください。")
        say("  - インターネットにつながっているか(会社のネットワークでは制限されていることがあります)")
        say("  - python.org から 64bit版の Python 3.13 を入れてから、もう一度実行する")
        say("解決しないときは、この画面の文字をすべてコピーして知らせてください。")
        return 1
    with open(MARK, "w") as f:
        f.write("ok\n")
    shutil.rmtree(TOOL, ignore_errors=True)
    say("準備ができました。")
    return 0


if __name__ == "__main__":
    sys.exit(main())

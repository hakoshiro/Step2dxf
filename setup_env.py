#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 hakoshiro
"""
setup_env.py - step2dxf を動かすための環境を、このフォルダの .venv に作る

Windowsでは step2dxf.bat から初回だけ自動で呼ばれる。手動で使うときは
    python setup_env.py

CADライブラリ(cadquery-ocp-novtk)は、64bit版の Python 3.10 〜 3.14 用しか配布されて
いない。今のPythonが対象外なら、PCに入っている別のPythonを探し、なければ対応する
Pythonを uv で取得する(PCに入っているPythonは変更しない)。

すでにある .venv と .uv は削除しない。使えるものはそのまま使い、足りないものだけを
入れる。使えない .venv は名前を変えて残す。

自動で取得できないときは、手動でダウンロードしたファイルを downloads フォルダに置けば使う。
    Python      *.tar.gz (python-build-standalone の install_only。展開しても、しなくてもよい)
    ライブラリ  *.whl
Pythonは .python に、ライブラリは .venv に入れるので、準備が終われば downloads は削除してよい。
"""
import glob
import os
import shutil
import subprocess
import sys
import tarfile
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
VENV = os.path.join(HERE, ".venv")
TOOL = os.path.join(HERE, ".uv")
MANUAL = os.path.join(HERE, "downloads")     # 手動でダウンロードしたファイルの置き場所
PYTHON = os.path.join(HERE, ".python")       # そのPythonを入れる場所。.venv が使い続ける
MARK = os.path.join(VENV, "step2dxf-ready.txt")
WINDOWS = os.name == "nt"
PACKAGES = ["cadquery-ocp-novtk>=7.9,<9", "ezdxf>=1.3,<2"]
VERSIONS = [(3, 13), (3, 12), (3, 14), (3, 11), (3, 10)]
# 自動で取得できないときに案内するPython (uvが取得するものと同じ配布元)
PYTHON_RELEASES = "https://github.com/astral-sh/python-build-standalone/releases"
PYTHON_FILE = (PYTHON_RELEASES + "/download/20261215/cpython-3.13.18%2B20261215"
               "-x86_64-pc-windows-msvc-install_only_stripped.tar.gz")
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
    """対応するPythonがPCにないとき: uv を使って取得する。uv は次回も使えるよう .uv に残す"""
    uv = os.path.join(TOOL, "bin", "uv.exe" if WINDOWS else "uv")
    if not works([uv, "--version"]):
        say("対応するPythonが見つからないので、専用のPythonを取得します。")
        if not run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--upgrade",
                    "--target", TOOL, "uv"]):
            return False
    request = "cpython-3.13-windows-x86_64-none" if WINDOWS else "3.13"
    return run([uv, "venv", "--seed", "--python", request, VENV])


def works(command):
    """コマンドが正常に終わるか"""
    try:
        return subprocess.call(command, cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
    except OSError:
        return False


def libraries_ready():
    return works([venv_python(), "-c", "import step2dxf, tkinter"])


def rename(old, new):
    """名前を変える。ウイルス対策ソフトなどが一時的に使っていることがあるので、少し待って試し直す"""
    for wait in (1, 2, 3, 0):
        try:
            return os.rename(old, new)
        except PermissionError:
            if not wait:
                raise
            time.sleep(wait)


def set_aside(path):
    """使えないフォルダを、消さずに別の名前で残す"""
    name, n = os.path.basename(path), 1
    while os.path.lexists("%s-old%d" % (path, n)):
        n += 1
    old = "%s-old%d" % (path, n)
    try:
        rename(path, old)
    except OSError as e:
        say("  %s の名前を変えられませんでした: %s" % (name, e))
        say("  step2dxf や、%s を使っているほかのプログラムを閉じてから、もう一度実行してください。" % name)
        return False
    say("  今の %s は使えないので %s に名前を変えました(不要なら削除してかまいません)"
        % (name, os.path.basename(old)))
    return True


def extract(archive, folder):
    """Pythonの圧縮ファイルを展開する。できなければ理由を表示して False"""
    say("  %s を展開しています" % os.path.basename(archive))
    try:
        with tarfile.open(archive) as tar:
            if hasattr(tarfile, "data_filter"):
                tar.extractall(folder, filter="data")
            else:
                tar.extractall(folder)
        return True
    except (tarfile.TarError, EOFError, zlib.error, OSError) as e:
        say("    展開できませんでした。ダウンロードが途中で切れた可能性があります: %s" % e)
        return False


def copy_folder(source, folder):
    """手で展開されたPythonをコピーする。できなければ理由を表示して False"""
    say("  %s をコピーしています" % source)
    try:
        shutil.copytree(source, os.path.join(folder, "python"), symlinks=True)
        return True
    except (shutil.Error, OSError) as e:
        say("    コピーできませんでした: %s" % e)
        return False


def manual_python():
    """手動で用意されたPythonを使う。downloads を消しても動くよう、.python に入れてから使う"""
    exe = "python.exe" if WINDOWS else os.path.join("bin", "python3")

    def usable(folder):
        command = [os.path.join(folder, exe)]
        found = probe(command) if os.path.exists(command[0]) else None
        if found and found[1]:
            say("  %s : Python %s %s" % (folder, found[0], found[1]))
        return bool(found) and found[1] is None

    if usable(PYTHON):
        say("  .python にあるPythonを使います")
        return [os.path.join(PYTHON, exe)]

    downloads = glob.escape(MANUAL)
    # 手で展開した場合は、圧縮ファイルと同じ名前のフォルダの中に入ることもある
    folders = [f for f in [os.path.join(MANUAL, "python")] + sorted(glob.glob(os.path.join(downloads, "*", "python")))
               if os.path.exists(os.path.join(f, exe))]
    archives = sorted(glob.glob(os.path.join(downloads, "*.tar.gz")))
    part = PYTHON + "-part"         # 途中で止まっても、半端なものを使わないようにする
    for prepare_python, source in [(extract, a) for a in archives] + [(copy_folder, f) for f in folders]:
        shutil.rmtree(part, ignore_errors=True)
        if prepare_python(source, part):
            if usable(os.path.join(part, "python")):
                if os.path.lexists(PYTHON) and not set_aside(PYTHON):
                    return None
                rename(os.path.join(part, "python"), PYTHON)
                shutil.rmtree(part, ignore_errors=True)
                return [os.path.join(PYTHON, exe)]
            say("    このPCでは使えません")
    shutil.rmtree(part, ignore_errors=True)
    return None


def make_venv():
    say("[1/2] Pythonを探しています")
    python = find_python() or manual_python()
    if python:
        return run(python + ["-m", "venv", VENV])
    if make_with_uv():
        return True
    os.makedirs(MANUAL, exist_ok=True)
    say()
    say("Pythonを自動で取得できませんでした。手動でダウンロードすると続けられます。")
    if WINDOWS:
        say("  1. 次のファイルをブラウザーでダウンロードします(約21MB。別のPCでもかまいません)")
        say("     " + PYTHON_FILE)
    else:
        say("  1. 次のページから、このPC用の install_only の .tar.gz (Python 3.10 〜 3.14) をダウンロードします")
        say("     " + PYTHON_RELEASES)
    say("  2. 展開せずに、次のフォルダに置きます")
    say("     " + MANUAL)
    say("  3. もう一度 %s を実行します" % ("step2dxf.bat" if WINDOWS else "setup_env.py"))
    return False


def install_libraries():
    say("[2/2] ライブラリを入れています(約80MB)")
    if not works([venv_python(), "-m", "pip", "--version"]):      # uv で作った .venv には pip がない
        if not run([venv_python(), "-m", "ensurepip"]):
            return False
    pip = [venv_python(), "-m", "pip", "install", "--disable-pip-version-check", "--only-binary", ":all:"]
    if glob.glob(os.path.join(glob.escape(MANUAL), "*.whl")):
        say("  downloads に置かれたファイルを使います")
        if run(pip + ["--no-index", "--find-links", MANUAL] + PACKAGES):
            return True
        say("  足りない分をインターネットから取得します")
        pip += ["--find-links", MANUAL]
    if run(pip + PACKAGES):
        return True
    os.makedirs(MANUAL, exist_ok=True)
    say()
    say("ライブラリを自動で取得できませんでした。手動でダウンロードすると続けられます。")
    say("  1. インターネットにつながる、Pythonの入ったPCで次を実行します")
    target = "--platform win_amd64 " if WINDOWS else ""
    version = probe([venv_python()])[0]
    say("     python -m pip download --only-binary :all: %s--python-version %s -d downloads %s"
        % (target, version, " ".join('"%s"' % p for p in PACKAGES)))
    say("  2. できた downloads フォルダの中身(.whl)を、すべて次のフォルダに置きます")
    say("     " + MANUAL)
    say("  3. もう一度 %s を実行します" % ("step2dxf.bat" if WINDOWS else "setup_env.py"))
    return False


def prepare():
    if os.path.lexists(VENV):
        say("今ある .venv を確認しています")
        found = probe([venv_python()])
        if found and found[1] is None:
            if libraries_ready():
                say("  そのまま使えます")
                return True
            say("  足りないライブラリを追加します")
            return install_libraries() and libraries_ready()
        if not set_aside(VENV):
            return False
    return make_venv() and install_libraries() and libraries_ready()


def main():
    say("step2dxf の準備をします。初回だけ、数分かかることがあります。")
    say()
    ok = prepare()
    say()
    if not ok:
        say("準備は完了していません。")
        say("python.org から 64bit版の Python 3.13 を入れて、もう一度実行する方法もあります。")
        say("解決しないときは、この画面の文字をすべてコピーして知らせてください。")
        return 1
    with open(MARK, "w") as f:
        f.write("ok\n")
    say("準備ができました。")
    if os.path.isdir(MANUAL):
        say("downloads フォルダは、もう削除してかまいません。")
    return 0


if __name__ == "__main__":
    sys.exit(main())

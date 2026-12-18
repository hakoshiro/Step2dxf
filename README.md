# step2dxf

STEPファイル(3D)から2DのDXFファイルを作成するプログラムです。
プレビューを見ながら、出力する面やかくれ線の有無を選んで、実寸(mm)で書き出せます。

![step2dxf の画面](docs/screenshot.png)

## インストール

64bit(x64)版の Python 3.10 〜 3.14 で動きます。

**Windows**

1. 「Code」→「Download ZIP」でダウンロードし、「すべて展開」します。
2. `step2dxf.bat` をダブルクリックします。

初回だけ、必要なライブラリ(約80MB)を自動で取得します。対応するPythonがPCになければ、このフォルダ専用に取得します。

**Mac / Linux**(tkinter が必要)

```
python3 setup_env.py
.venv/bin/python step2dxf_gui.py
```

## 使い方

STEPファイルを開き、出し方を選んで「DXFに書き出す」を押します。

| 出し方 | 内容 |
|---|---|
| 投影図 | 正面・平面・側面・背面・下面・等角図から選びます(複数可)。かくれ線の有無、第三角法・第一角法も選べます |
| 断面 | 切る向きと位置を指定します |
| 面の輪郭 | 平面を1つ選び、穴を含む輪郭を出します。レーザー加工などの板物向けです |

図が横倒しになるときは「モデルの向き」を変えてください。
寸法線、中心線、ハッチング、曲げ板金の展開には対応していません。

### コマンドで使う

```
.venv\Scripts\python step2dxf.py part.step
.venv\Scripts\python step2dxf.py part.step --views front,top,right,iso --no-hidden
.venv\Scripts\python step2dxf.py part.step --section z=10
.venv\Scripts\python step2dxf.py part.step --face
```

複数のファイルをまとめて指定できます。ほかのオプションは `--help` で確認できます。

## ライセンス

[MIT License](LICENSE) © 2026 hakoshiro

次のライブラリを使っています(同梱はしていません)。

- [Open CASCADE Technology](https://dev.opencascade.org/): LGPL-2.1(例外条項つき)
- [cadquery-ocp-novtk](https://pypi.org/project/cadquery-ocp-novtk/): Apache-2.0
- [ezdxf](https://github.com/mozman/ezdxf): MIT

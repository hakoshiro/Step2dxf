# step2dxf

STEPファイル(3D)から2DのDXFファイルを作成するプログラムです。
プレビューを見ながら、出力する面やかくれ線の有無を選んで、実寸(mm)で書き出せます。

![step2dxf の画面](docs/screenshot.png)

## インストール

64bit(x64)版の Python 3.10 〜 3.14 で動きます。

**Windows**

1. 「Code」→「Download ZIP」でダウンロードし、「すべて展開」します。
2. `step2dxf.bat` をダブルクリックします。

初回だけ、必要なライブラリ(約80MB)を自動で取得します。対応するPythonがPCになければ、それも取得します(今あるPythonは変更しません)。
自動で取得できないときは、画面の案内に従って、手動でダウンロードしたファイルを `downloads` フォルダに置いてください。準備が終わったら `downloads` は削除できます。

**インストール済みのPythonを使う場合**(Mac / Linux もこちら。tkinter が必要)

```
pip install cadquery-ocp-novtk ezdxf
python step2dxf_gui.py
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

インストール済みのPythonに、上の `pip install` でライブラリを入れてから使います。

```
python step2dxf.py part.step
python step2dxf.py part.step --views front,top,right,iso --no-hidden
python step2dxf.py part.step --section z=10
python step2dxf.py part.step --face
```

複数のファイルをまとめて指定できます。ほかのオプションは `--help` で確認できます。

## ライセンス

[MIT License](LICENSE) © 2026 hakoshiro

次のライブラリを使用しています(同梱はしていません)。

- [Open CASCADE Technology](https://dev.opencascade.org/): LGPL-2.1(例外条項つき)
- [cadquery-ocp-novtk](https://pypi.org/project/cadquery-ocp-novtk/): Apache-2.0
- [ezdxf](https://github.com/mozman/ezdxf): MIT

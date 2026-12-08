# Drawsmith

*English summary:* drawsmith draws figures for documents from text (Mermaid, PlantUML,
Graphviz, chart JSON and shapes JSON) into SVG and PNG, and charts and shapes also into
editable PowerPoint and Excel objects. It runs offline, reports problems as `file:line: message`
so an agent can fix them, and ships with an agent skill. Messages and documentation are in Japanese.

Mermaid・PlantUML・Graphviz・matplotlib で書いた図の文字と、図形を自由に組み合わせた図（JSON）、数値のグラフ（JSON）を、一つの入口から SVG と PNG に描く道具。
エージェントが、調べた結果を説明や資料（PowerPoint・Word・Excel）に図として添えるために作った。

- 誤りと注意は `ファイル:行: 内容` の形にそろえて返すので、そのまま直せる
- ネットにつながずに描く（図の文字も図も外に出さない）。外に出せない図にも使える
- Markdown の中の図のブロックをまとめて描ける

設計の考え方は [DESIGN.md](DESIGN.md)、エージェント向けの使い方は [skills/drawsmith/SKILL.md](skills/drawsmith/SKILL.md)。

## 入れ方

```
python -m pip install --user -e .
drawsmith doctor                 # 使えるエンジンを調べる
drawsmith setup mermaid          # Node.js が要る。入っている Chrome / Edge を使う
drawsmith setup plantuml         # Java 11 以降が要る。MIT 版の jar を落としてハッシュを確かめる
drawsmith setup python           # Windows。.py の図を動かす箱と、その中で使う Python（numpy・matplotlib 入り）
```

Graphviz（`dot`）と matplotlib は、それぞれ普通に入れておく。図形（`.shapes.json`）は何も要らない（PNG には Chrome か Edge が要る）。
グラフ（`.chart.json`）は matplotlib で描き、PowerPoint のグラフには python-pptx、Excel のグラフには openpyxl が要る（`pip install -e .[pptx,xlsx]`）。

ネットにつながらない環境では、次のようにする。

- PlantUML：ネットにつながる PC で落とした jar を、ハッシュつきで入れる
  ```
  drawsmith setup plantuml --plantuml-jar plantuml-mit-1.2026.10.jar --plantuml-sha256 <ハッシュ>
  ```
- Mermaid：npm は利用者の `.npmrc` に従うので、社内のレジストリ（ミラー）があればそのまま `drawsmith setup mermaid` で入る。
  それもない環境では、ネットにつながる同じ OS の PC で `drawsmith setup mermaid` を実行し、
  できた `%LOCALAPPDATA%\drawsmith\mermaid` フォルダを、そのまま同じ場所へ写す（依存も含めて丸ごと入っているため）
- 箱で使う Python：ネットにつながる PC で、python.org の `python-3.13.17-embed-amd64.zip` と、
  `pip download --only-binary=:all: --platform win_amd64 --python-version 3.13 -r requirements.txt -d wheels`
  （`requirements.txt` は `src/drawsmith/engines/python/` のもの）で wheel を落とし、手元から入れる（どちらも固定したハッシュで確かめる）
  ```
  drawsmith setup python --python-zip python-3.13.17-embed-amd64.zip --python-wheels wheels
  ```

## 使い方

```
drawsmith render 流れ.mmd クラス.puml 呼び出し.dot 構成.shapes.json [--json] [--open]
drawsmith render 計測.py --allow-script --input 計測.csv   # matplotlib のスクリプトは、付けたときだけ箱の中で動かす
drawsmith render 説明.md                     # 図のブロックを描いて 説明.rendered.md を作る
drawsmith render 流れ.mmd --theme mono       # 白黒で印刷しても読める色（DRAWSMITH_THEME=mono でも）
drawsmith render 流れ.mmd --theme 資料.pptx  # その資料のテーマの色とフォントで描く
drawsmith render 流れ.mmd --fit slide        # スライドに収めたときの文字の大きさを出す（page は A4 縦の本文）
drawsmith render 流れ.mmd --fit slide --min-pt 18  # 発表用：スライドで本文が 18 pt 未満なら注意にする（2 回描くと、この図の文字の上限も出る）
drawsmith render 流れ.dot --fit slide --mode read  # 読む用（画面で拡大して読む解説）：合格の線を 10 pt に下げ、パターンの文字を既定で 12 pt にする
drawsmith render 流れ.dot --png-scale 2      # PNG を 2 倍の大きさで描く（1〜4。SVG を貼れない先で、拡大して読むとき）
drawsmith render 流れ.mmd --strict           # 注意（文字の重なり、小さすぎる文字など）が残れば失敗にする
drawsmith render 構成.shapes.json --format svg,png,pptx   # PowerPoint で直せる図形のスライドも出す
drawsmith render 流れ.mmd --format svg,pptx  # Mermaid などの図は、絵（SVG、PNG つき）を置いたスライドとして出す
drawsmith render 依存.dot --format svg,pptx  # Graphviz の図は、dot が並べたとおりの直せる箱と矢印のスライドになる
drawsmith render 売上.chart.json --format svg,png,pptx,xlsx   # PowerPoint・Excel のグラフそのものも出す
drawsmith show 流れ.svg 計測.svg             # 一覧のページにまとめて開く
drawsmith plan 流れ.mmd 説明.md              # 描かずに、読むもの・書くもの・書けない理由を出す
drawsmith verify 流れ.mmd 売上.chart.json    # 出力がいまの図の文字のもので、変わっておらず、開けて、データが合うか
drawsmith verify 図.shapes.json --format png # 今回描いた形式だけを調べる（.md を渡せば、描いた図をすべて辿る）
drawsmith recover 出力のフォルダ             # 前の失敗で戻しきれていない出力を戻し、壊れた記録を直す
drawsmith patterns                           # スライドの定番の図（パターン）の一覧。patterns <名前> で見本、--gallery <フォルダ> で全部を描いて見る
drawsmith capabilities                       # どの項目がどの形式でどう出るか
```

描いた出力の持ち主と新しさは、出力のフォルダの `.drawsmith.json` に記録する（描いたものの写しは持たない）。
入力は上書きしない。人が置いたファイルや、描いたあとで人が直したファイルは、`--force` のときだけ上書きする。
Office で直したあとは、その Office のファイルが正本になる（描き直すと手直しは消える）。

| 拡張子 | エンジン |
|---|---|
| `.mmd` `.mermaid` | Mermaid（mermaid-cli、通信を塞いだブラウザで描く） |
| `.puml` `.plantuml` `.pu` | PlantUML（SANDBOX で動かす） |
| `.dot` `.gv` | Graphviz |
| `.py` | matplotlib（Python のコードとして動かすので、`--allow-script` を付けたときだけ描く。Windows では、OS が通信もファイルも閉じた箱の中で、スクリプトと `--input` で渡したファイルの写しだけを見せて動かす。スクリプトは図を描くだけ。保存はこの道具が行う） |
| `.shapes.json` | 図形（自前。重なりやはみ出しを注意として返す。draw.io の形式でも出せる）。`"pattern"` を書けば、シーケンス図・フローチャート・比較・構成などの定番の図を、言いたいことだけから並べる |
| `.chart.json` | 数値のグラフ（棒・折れ線・積み上げ・円・散布図。PowerPoint・Excel で直せるグラフとしても出せる） |
| `.md` `.markdown` | 中の `mermaid`・`plantuml`・`dot`・`shapes`・`chart` のブロック |

図の文字が変わっていなければ描き直さない（`--no-cache` で描き直す）。

スライドの定番の図は、図形の JSON にパターンで書ける。並べ方・色・文字の大きさ（スライドで 18 pt）は道具が決め、PowerPoint では資料のテーマの色の図形のグループになる。

```
{"pattern": "flow", "numbered": true, "steps": [{"text": "受け付ける"}, {"id": "q", "text": "在庫がある？", "no": "end"}, {"text": "出荷する"}, {"id": "end", "text": "終わり", "end": true}]}
```

図形（`.shapes.json`）は、draw.io で直せる形式でも出せる。箱も線も draw.io の部品になり、線は箱につながったまま開く。

```
drawsmith render 構成.shapes.json --format svg,png,drawio
```

## テスト

```
python tools/run_tests.py           # 全部（3 分ほど）
python tools/run_tests.py --quick   # ブラウザ・Java・matplotlib を使わない速いテストだけ（10 秒ほど）
```

入っていないエンジンのテストは飛ばし、飛ばしたテストを名前つきで出す（飛ばしたテストは、何も確かめていない）。

pyproject.toml が約束するいちばん古い版（Python 3.10、matplotlib 3.6、python-pptx 1.0、openpyxl 3.1）でも確かめる。
一度だけ仮想環境を作り、その Python を環境変数 `DRAWSMITH_OLDEST_PYTHON` に置くと、push の前にそれでも全部のテストが流れる。

```
py -3.10 -m venv %LOCALAPPDATA%\drawsmith-oldest
%LOCALAPPDATA%\drawsmith-oldest\Scripts\python -m pip install "matplotlib==3.6.*" "numpy<2" "python-pptx==1.0.0" "openpyxl==3.1.0" pillow
set DRAWSMITH_OLDEST_PYTHON=%LOCALAPPDATA%\drawsmith-oldest\Scripts\python.exe
```

リポジトリを取ってきたら、一度だけ次を実行して、Git のフックを有効にする。
コミットの前に速いテストが（コードかテストが変わったときだけ）、push の前に全部のテストが流れる。

```
git config core.hooksPath .githooks
```

スキルが役に立つかを測る方法は [evals/README.md](evals/README.md)。

## ライセンス

MIT（[LICENSE](LICENSE)）

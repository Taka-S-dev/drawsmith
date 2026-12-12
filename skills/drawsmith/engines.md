# Mermaid・PlantUML・Graphviz・matplotlib の注意

drawsmith のスキル（SKILL.md）から、これらの書き方で描く前に読む。

## Mermaid

- 記号を含むラベルは `"` で囲む：`A["取得(キャッシュあり)"]`
- ラベルは自動では折り返さない。長いラベルは `<br>` で自分で改行する：`Q{"節点が数十を超える<br>依存の関係？"}`
- 判断が続くフローチャートは、横（`LR`）にすると文字が小さくなりやすい。縦（`TD`）を先に試す
- `end` を節点の名前に使わない（フローチャートが壊れる）。`終了` や `done` にする
- シーケンス図の参加者に表示名を付けるときは `participant S as サーバー`
- シーケンス図で、自分への矢印（`F->>F: 文`）はラベルが生存線と重なる。中で何をするかは `Note right of F: 文` で横に書く
- `alt` / `loop` の見出しは中央に置かれ、生存線がかかることがある。短く書く
- 色やスタイル（`style`、`classDef`）は、意味の区別に要るときだけ使う
- Mermaid のエラーで「「{」が閉じていない」のように言われたら、その行の括弧を閉じる。行番号は閉じ忘れた行を指す
- Mermaid の図を draw.io で直したいと言われたら、draw.io の「挿入」→「高度」→「Mermaid」に Mermaid の文字を貼れば図形に変わる、と伝える（drawsmith は Mermaid を draw.io の形式にしない）

## PlantUML

- `@startuml` と `@enduml` で囲む。1 つのファイルに図は 1 つ
- `!include` で読めるのは、jar に入っている標準ライブラリ（`!include <C4/C4_Container>` など）だけ。ほかのファイルや URL は止められる
- `@startdot` は使えない。Graphviz の図は `.dot` のファイルに書く
- 並べ方は PlantUML の中の Smetana が受け持つ（外の Graphviz は使わない）。クラス図・C4 も描ける

## Graphviz

- 横に長い流れは `rankdir=LR;`
- 箱にしたいときは `node [shape=box];`。まとまりは `subgraph cluster_名前 { label="..."; ... }`
- フォントは指定しなくてよい（日本語のフォントが既定で入る）
- `--format pptx` は、dot が並べた位置のまま、PowerPoint で直せる箱と矢印になる。矢印は箱にくっついたまっすぐか折れ線のコネクタ（dot の曲線はそのまま写らない）。
  見えない部品（`style=invis`）と `rank=same` の組は描かない。線の色・太さ・図のタイトル（`label`）は写る。
  `xlabel`・`headlabel`・`taillabel` は写らず、矢印がほかの箱を横切るところはメモで知らせる（PowerPoint で直せる）。
  HTML のラベル・`record`・ポート（`a:p1`）・自分へ戻る線（`a -> a`）があると、メモを出して絵のスライドにする

## matplotlib

- 数値のグラフは、まずグラフの JSON（`.chart.json`）で描けないかを考える。コードを動かさずに描け、PowerPoint・Excel で直せる形でも出せる
- `.py` は Python のコードとして動くので、`--allow-script` を付けたときだけ描かれる（付けないと `SCRIPT_NOT_ALLOWED`）。
  自分で書いたスクリプトと、人から渡されて中身を読み終えたスクリプトにだけ付ける
- スクリプトは箱の中で動く。見えるのはスクリプトと、`--input データ.csv` で渡したファイルの写しだけ（渡していないファイルは「ない」）。
  通信も、ほかのプログラムの起動もできない。書いたファイルは、図のほかは捨てられる
- 箱が使えないと `ISOLATION_UNAVAILABLE`。Windows なら、人に確かめてから `drawsmith setup python` で入れる。
  入れられないときに `--no-isolation` を付けるかは、人に決めてもらう（箱なしで、中の見張りだけで動く）
- スクリプトは図を描くだけにする。`savefig` は呼ばない（保存は drawsmith が行う）。`plt.show()` はあってもよい
- 日本語のフォントは drawsmith が設定するので、スクリプトでは設定しない
- データはスクリプトに書くか、スクリプトの隣のファイルから読む（スクリプトのフォルダで動く）
- 軸のラベルには単位を書く。1 つの図に言いたいことは 1 つ
- 図を 2 枚作ると `図-1.svg`、`図-2.svg` のように番号付きで出る

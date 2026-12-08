# 図形（.shapes.json）の書き方


```json
{
  "items": [
    {"id": "web", "type": "round", "x": 0, "y": 0, "text": "画面"},
    {"id": "api", "type": "rect", "at": {"right_of": "web", "gap": 140}, "text": "API サーバー", "style": "primary"},
    {"id": "db", "type": "cylinder", "at": {"below": "api"}, "text": "注文 DB"},
    {"type": "arrow", "from": "web", "to": "api", "label": "HTTPS"},
    {"type": "arrow", "from": "api", "to": "db"},
    {"type": "frame", "contains": ["api", "db"], "label": "社内ネットワーク"},
    {"type": "note", "id": "memo", "at": {"right_of": "db"}, "text": "夜間に\nバックアップ"},
    {"type": "path", "points": [[0, 200], [80, 185], [160, 210]], "smooth": true, "stroke": "#D93025", "width": 3},
    {"type": "text", "x": 170, "y": 205, "text": "← ここが遅い", "style": "danger", "bold": true}
  ]
}
```

- **箱**：`rect`、`round`（角の丸い四角）、`ellipse`、`diamond`、`cylinder`（DB）、`note`（付箋）。
  `text` の改行は `\n`。大きさ `w`・`h` は書かなければ文字に合わせて決まる（書くと、はみ出しが注意になる）
- **置き場所**：座標で置くより、`"at": {"right_of" | "left_of" | "below" | "above": "id", "gap": 48}` で、ほかの箱を基準に置くほうが崩れない。
  最初の 1 つだけ `x`・`y` で置き、残りは `at` でつなげる。座標は左上が原点、右と下が正
- **線**：`arrow`（矢印）と `line`（矢じりなし）。`from`・`to` は箱の id か `[x, y]`。`style` を書くとその色の枠線の色になる
  （`muted` は灰色。生存線・区切り・囲みのような骨組みの線を下げ、主役の矢印を目立たせる）。
  `route` は `straight`（既定）、`elbow`（直角に 2 回曲がる）、`corner`（直角に 1 回）。`label`、`dashed`、`head`（`end`・`start`・`both`・`none`）
- **囲み**：`frame` に `contains` で箱の id を並べると、まわりに破線の枠と見出しが付く。`x`・`y`・`w`・`h` で場所を決めた囲み（背景の帯）も書ける
- **フリーハンド**：`path` に `points` を並べる。`smooth: true` でなめらかな曲線、`closed: true` で閉じる。SVG のパス（`"d": "M 0 0 C ..."`）も書ける。
  強調の丸、手書き風の矢印、下線、雲のような簡単な形に使う。人物やアイコンのような細かい絵は描かない（座標を頭で決めるので崩れる）。
  丸や矢印が箱や線を横切るのはかまわない（注意は出ない）。文字にかかると注意が出る。塗った形（`fill`）の中に置く文字は、形より後に書く。
  何に線を引いたのかが伝わる近さに置けているかは、道具では判断できないので PNG で見る
- **自由な文字**：`text`（`x`・`y` が文字の左の中央。`anchor` を `middle` にすると中央）
- **色**：`style` に `default`、`primary`、`accent`、`success`、`danger`、`warning`、`muted`、`subtle`（淡い灰色に濃い文字）、`note`、`plain`、
  `strong`（アクセントで塗りつぶし、白い文字）、`strong2`（2 つめのアクセント）、`emphasis`（アクセントの文字と淡い地）。
  `success`・`danger`・`warning` はどの資料でも緑・赤・橙のまま。個別に `fill`・`stroke`・`color` も書けるが、色は意味の区別に要るときだけ使う
- **大きさ**：一番外の `"size": [幅, 高さ]`（cm）で、その大きさの図として置く（拡大して貼られない）
- 画像は置けない（外の画像を読まないため）
- **人があとで直す図**（資料に使う、手で手直ししたいと言われた）は、`--format svg,png,pptx` で PowerPoint の図形のスライド（`.pptx`）を、`--format svg,png,drawio` で draw.io の形式（`.drawio`）を出す。
  `.pptx` は 1 枚のスライドに図を 1 つのグループ（「図: ファイル名」）として描き、色はテーマ色、フォントは指定しない。別の資料に貼ると、その資料の色とフォントになる。矢印は箱につながったコネクタなので、箱を動かすとついてくる。`--theme 資料.pptx` を付けると、その資料をひな形にして作る。
  箱も線も draw.io の部品になり、線は箱につながったまま開く。フリーハンドも同じ形で入る。

どの項目がどの形式でどう出るか（そのまま・別の形で示す・使えない）は `drawsmith capabilities` で見られる。

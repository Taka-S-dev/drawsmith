# パターン（図形の JSON の `"pattern"`）の書き方


スライドの定番の図は、言いたいことだけを書けば、並べ方・色・文字の大きさを道具が決める。
どのパターンも同じ決まり（文字はスライドで 18 pt、地は淡い灰色、強調はアクセント 1 色、成功は緑・失敗は赤、余白の段階）で描くので、
並べても揃う。PowerPoint には図形の 1 グループで出て、貼った資料のテーマの色になる。

| 言いたいこと | パターン |
|---|---|
| 誰が誰に何を送るか、その順番 | `sequence` |
| 手順と判断・繰り返し（番号付き） | `flow` |
| 立場をまたぐ流れ（誰が何をして、何を渡し、結果がどう分かれるか） | `lanes` |
| 状態が段ごとにどう変わるか（並べ替えの各段など） | `states` |
| 数段の工程を左から右へ、各段の説明つき | `steps` |
| 前と後、案 A と案 B を項目ごとに比べる | `compare` |
| 構成・階層（上から下の層と、その中の部品） | `layers` |
| 予定・経緯と、いまどこか | `timeline` |
| 繰り返す流れ（PDCA など） | `cycle` |
| 2 つの軸で分類する（2×2 など） | `matrix` |
| 全体と部分（組織、分解） | `tree` |
| 中心と、それにつながるもの | `hub` |
| 要点の数値を大きく見せる | `numbers` |

```
drawsmith patterns            # 一覧
drawsmith patterns lanes      # その見本の図の文字（写して中身を書き換える）
drawsmith patterns --gallery 見本  # 全部の見本を描いて一覧のページで見る（見本ごとの PNG も出るので、画像として読める）
```

- **共通の項目**：`"font_size"` はスライドでの大きさ（pt、既定 18）。`"size": [15, 13]` は置く場所の大きさ（cm）で、
  その大きさいっぱいに並べ、その大きさで置かれる（スライドの左半分なら `[15, 13]` くらい）。収まらなければ注意が出る（図は切らずに全体を描くので、指定より大きくなる）。
  注意には、試し描きで確かめた直し方が出る（収まる `font_size` と、2 枚に分けるなら最初の何個までが 1 枚に収まるか）。その数のとおりに直す
- **種類で形と色が決まる**（`kind`。`lanes` の手順と `layers` の部品に書ける）：`data`（もの・データ：四角）、`process`（処理：角丸、強調色）、`product`（作られたもの：付箋）、
  `store`（DB）、`actor`（人・システム）、`start`・`end`、`success`・`danger`・`warning`（結果：意味の色）
- **番号**：`"numbered": true` で手順に ①②③ が付く（`sequence`・`flow`・`steps`・`cycle`・`states`）。図を 2 枚に分けたら、2 枚目は `"number_from": 6` のように続きの番号から始める。
  図の横にコードや本文を置くときは、同じ番号をコードの行末（`# ③`）や本文に書いて、目で行き来できるようにする。
  図は左、コードと要点は右に置き、図とコードの番号の数をそろえる
- **強調**：`"highlight": true` は 1 つか 2 つだけ（全部を強調すると何も目立たない）。塗りつぶしの色は強調だけに使われ、
  始まり・終わり・根・中心はアクセントの枠、ほかは灰色の地になる
- **スライドで縮んだら**（`TEXT_SHRUNK`）：項目を減らすか、図を分けるか、`size` でスライドの一部に置く大きさを決めて描き直す

書き方（どれも `drawsmith patterns <名前>` で完全な見本が出る）：

- `sequence`：`"participants": [{"id": "c", "label": "画面"}, ...]`、`"steps"` にやりとり `{"from": "c", "to": "s", "text": "注文を送る"}`
  （戻りは `"reply": true` で破線、`"dashed"`、`"both"`、`"activate": true` で処理中の帯）、メモ `{"note": "...", "right_of": "c"}`
  （`"step": true` で番号付きの手順）、まとまり `{"band": "1. 注文を受ける", "highlight": true, "steps": [...]}`・`{"loop": "商品ごと", "steps": [...]}`・
  `{"alt": [{"if": "成功", "steps": [...]}, {"if": "失敗", "steps": [...]}]}`、横の注記 `{"aside": "ここから先は後から届く"}`
- `flow`：`"steps"` に `{"id": "left", "text": "本が残る？", "no": "end"}`（判断。もう一方の答えは次の手順へ）、`{"text": "...", "next": "left"}`（戻る）、
  `{"id": "end", "text": "終わり", "end": true}`、強調は `"highlight": true`。同じ手順へ戻る線は 1 本にまとまり、判断から行く終わりはその横に置かれる。
  判断の両方の行き先を決めるなら `"yes": "id"` と `"no": "id"` を両方書く（「はい」で前に戻るときなど）。
  終わりが 2 つ以上あって意味が違うなら、`"style": "success"`（緑）・`"danger"`（赤）・`"warning"`（橙）で色を分ける。
  `"direction": "right"` で左から右に並べる（終わりは判断の下、戻る線は上を通る）。スライドは横長なので、手順が 6 つを超える流れは横のほうが大きく収まりやすい。
  縦で小さいと出たとき、横にすれば収まるなら注意がそう言う
- `lanes`：`"lanes": [{"label": "申請する人", "passes": "申請書", "steps": [{"text": "申請書に書く", "kind": "process"}, ...]}, ...]`。
  最後の手順に `"results": [{"if": "規程どおり", "text": "承認", "kind": "success"}, ...]` で結果の分かれ（条件は線のラベル。2 つまで。結果に分かれる立場は最後に置く）
- `states`：`"rows": [{"cells": ["A", {"text": "B", "as": "focus"}, "C"], "text": "1 件目"}]`（`as` は `focus`・`done`・`dim`。`"|"` で列を分ける）、`"legend"`
- `steps`：`"steps": [{"text": "審査", "detail": "2 営業日以内", "highlight": true}, ...]`
- `compare`：`"columns": [{"label": "今", "items": [...]}, {"label": "導入後", "items": [...], "highlight": true}]`、`"arrow": true`（前と後の 2 つのときだけ）
- `layers`：`"layers": [{"label": "API", "items": ["注文 API", {"text": "注文 DB", "kind": "store"}], "highlight": true}, ...]`（上から）
- `timeline`：`"events": [{"when": "4 月", "text": "要件定義"}, ...]`、`"now": "6 月"`
- `cycle`：`"steps": ["計画", "実行", "評価", "改善"]`、`"center": "改善の輪"`
- `matrix`：`"x": {"label": "効果", "values": ["小さい", "大きい"]}`、`"y"` も同じ、`"cells"`（最初の行がいちばん下）、`"highlight": [[行, 列]]`
- `tree`：`"root": {"text": "全体", "children": [{"text": "部分", "children": [...]}]}`
- `hub`：`"center": "認証基盤"`、`"around": ["メール", {"text": "経費", "label": "SAML"}]`、`"arrows": "out"`
- `numbers`：`"items": [{"label": "今", "value": "4.5", "unit": "時間"}, {"value": "約 9 倍", "text": "返答までの平均", "highlight": true}]`

パターンの図は描いたあと PowerPoint で手直しできる（`--format svg,png,pptx`）。決まった形に収まらない図だけ、図形（[shapes.md](shapes.md)）で自由に描く。

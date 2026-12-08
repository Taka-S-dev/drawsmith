"""Layers: what a system is built of, top to bottom.

    {"pattern": "layers",
     "layers": [
       {"label": "画面", "items": ["ブラウザ", "スマホアプリ"]},
       {"label": "API", "items": ["注文 API", "在庫 API"], "highlight": true},
       {"label": "データ", "items": [{"text": "注文 DB", "kind": "store"}, {"text": "在庫 DB", "kind": "store"}]}]}

Every layer is a band of one width with its name on the left; the parts of a
layer sit in a row inside it, all parts of the figure one width, so the
layers line up as a grid. The highlighted layer (the one the slide is
about) gets an accent band; the others are grey.
"""

from __future__ import annotations

from .base import KINDS, Figure, Source, box_size, check_keys, entries, flag, kind_of, measure, text_of, wrap

KEYS = {"layers"}


def layout(src: Source, data: dict, fig: Figure, area) -> None:
    t = fig.tokens
    body = t.body
    raw = data.get("layers")
    if not isinstance(raw, list) or not 2 <= len(raw) <= 8:
        src.error(src.at("layers"), 'layers に層を上から 2 つ以上並べる（[{"label": "画面", "items": ["ブラウザ"]}, ...]）')
        src.raise_errors()
    layers = []
    for n, layer in enumerate(raw):
        line = src.at("layers", n)
        if not isinstance(layer, dict):
            src.error(line, f"layers[{n}] は {{\"label\": ..., \"items\": [...]}} の形にする")
            continue
        check_keys(src, f"layers[{n}] ", layer, {"label", "items", "highlight"}, line)
        items = entries(src, layer.get("items"), ("layers", n, "items"), f"layers[{n}] の items", {"kind"},
                        '["注文 API", {"text": "注文 DB", "kind": "store"}]', low=1, high=6)
        for k, item in enumerate(items):
            item["kind"] = kind_of(src, item.get("kind"), f"layers[{n}] の items[{k}] の ", item["line"], "plain")
        layers.append({"label": text_of(src, layer.get("label"), f"layers[{n}] の label ", line), "items": items,
                       "highlight": flag(src, layer, "highlight", f"layers[{n}] ", line), "line": line})
    src.raise_errors()

    # Names wrap at about six characters, wider when a word in them is longer
    # (プライベートサブネット stays whole), up to twelve.
    from .base import _ATOM

    words = [a for l in layers for a in _ATOM.findall(l["label"]) if not a.isspace()]
    name_w = min(max([t.em(6)] + [measure(a, body)[0] for a in words]), t.em(12))
    label_w = max(measure(wrap(l["label"], name_w, body), body)[0] for l in layers) + t.em(1.2)
    most = max(len(l["items"]) for l in layers)
    gap = t.em(0.6)
    part_w = max(box_size(wrap(i["text"], t.em(9), body), body, t, min_w=t.em(6))[0] for l in layers for i in l["items"])
    if area:
        part_w = max(part_w, (area[0] - label_w - t.em(1.2) - gap * (most - 1)) / most)
    inner = most * part_w + gap * (most - 1)
    band_w = label_w + inner + t.em(1.2)
    part_h = max(box_size(wrap(i["text"], part_w - 2 * t.pad, body), body, t)[1] for l in layers for i in l["items"])
    # A band holds its parts and its own name, which may wrap to three lines.
    label_h = max(measure(wrap(l["label"], name_w, body), body)[1] for l in layers)
    band_h = max(part_h, label_h) + t.em(1.0)
    y = 0.0
    for layer in layers:
        fig.at = layer["line"]
        fig.area(0, y, band_w, band_h, style="emphasis" if layer["highlight"] else "subtle", stroke="none")
        label = wrap(layer["label"], name_w, body)
        fig.text(t.em(0.6), y + band_h / 2, label, size=body, bold=True, style="emphasis" if layer["highlight"] else "default")
        # A layer with fewer parts spreads them over the same width, centred.
        count = len(layer["items"])
        each = (inner - gap * (count - 1)) / count
        for k, item in enumerate(layer["items"]):
            shape, style, bold = KINDS[item["kind"]]
            fig.at = item["line"]
            x = label_w + k * (each + gap)
            fig.box(x, y + (band_h - part_h) / 2, each, part_h, wrap(item["text"], each - 2 * t.pad, body),
                    kind=shape, style="default" if style == "primary" else style, bold=bold)
        y += band_h + t.em(0.3)


def crowded(data: dict) -> str:
    """What makes the figure wide: the layer with the most parts sets the width
    of every band, so it is the one to divide or shorten."""
    layers = [layer for layer in data.get("layers", []) if isinstance(layer, dict) and isinstance(layer.get("items"), list)]
    if not layers:
        return ""

    def text(item) -> str:
        return str(item.get("text", "")) if isinstance(item, dict) else str(item)

    widest = max(layers, key=lambda layer: (len(layer["items"]), sum(len(text(i)) for i in layer["items"])))
    count = len(widest["items"])
    if count < 3:
        return ""
    name = widest.get("label") or f"layers[{layers.index(widest)}]"
    half = -(-count // 2)
    return (f"いちばん部品の多い層「{name}」（{count} 個）がすべての帯の幅を決めている。"
            f"その層を 2 つの層に分ける（{half} 個と {count - half} 個）か、部品の名前を短くする")

"""Whether what was handed over can be trusted, file by file.

For a source, by the record of the folder its outputs are in:

- current: every output was drawn from the source as it is now, and from the
  files the drawing read (data next to a script) as they are now;
- intact: every output is as it was written (no one changed it since);
- opens: each file can be read by a reader of its kind: the SVG is parsed as
  XML, the PNG's image data is decompressed (and decoded by Pillow when it is
  there), a workbook or deck is read by openpyxl or python-pptx when they are
  there, else checked part by part. This is not the same as opening the file
  in Office, which this does not do;
- matches: for a chart, the workbook and the deck hold the source's series
  names, categories, and values (x and y for a scatter chart).

A Markdown file stands for its rendered copy and every diagram drawn from it.
With `formats`, only the outputs of those formats are looked at (what one run
was asked to make), and an asked format with no output is a problem.

A file that exists is not, by that alone, a delivery.
"""

from __future__ import annotations

import re
import struct
import zipfile
import zlib
from pathlib import Path

STALE = "いまの図の文字（か、描くときに読んだファイル）より前に描いたもの"


def verify(source: Path, out_dir: Path | None = None, search: list[Path] | None = None, formats: list[str] | None = None) -> dict:
    """The state of a source's outputs: {"source", "ok", "status", "outputs": [...], "problems": [...]}."""
    from . import markdown

    source = Path(source)
    if source.suffix.lower() in markdown.EXTENSIONS:
        return _verify_markdown(source, out_dir, formats)
    return _verify_source(source, out_dir, search, formats)


def _verify_markdown(source: Path, out_dir: Path | None, formats: list[str] | None) -> dict:
    from . import markdown

    report = {"source": str(source), "ok": False, "status": "", "outputs": [], "problems": [], "parts": []}
    if not source.is_file():
        report.update(status="no-source", problems=["Markdown のファイルがない"])
        return report
    try:
        document = markdown.extract(source, Path(out_dir) if out_dir is not None else None)
    except markdown.MarkdownError as e:
        report.update(status="broken", problems=[str(e)])
        return report
    # The rendered copy and the extracted sources are outputs of the document itself.
    parts = [_verify_source(source, document.rendered.parent, None, None, figure=document.rendered.name, kind_ok=True)]
    for block in document.blocks:
        # The extracted source, written from the document, then what it drew.
        parts.append(_verify_source(source, block.path.parent, None, None, figure=block.path.name, kind_ok=True))
        parts.append(_verify_source(block.path, None, None, formats))
    report["parts"] = parts
    report["outputs"] = [o for part in parts for o in part["outputs"]]
    report["problems"] = [f"{Path(part['source']).name}: {p}" for part in parts for p in part["problems"]]
    report["warnings"] = [f"{Path(part['source']).name}: {w}" for part in parts for w in part.get("warnings", [])]
    statuses = [part["status"] for part in parts]
    report["status"] = next((s for s in ("broken", "unrecorded", "stale") if s in statuses), "ok")
    report["ok"] = all(part["ok"] for part in parts)
    return report


def _verify_source(
    source: Path,
    out_dir: Path | None,
    search: list[Path] | None,
    formats: list[str] | None,
    figure: str | None = None,
    kind_ok: bool = False,
) -> dict:
    from .adapters import adapter_for, source_stem
    from .manifest import Manifest, ManifestError, file_hash, same_path

    report = {"source": str(source), "ok": False, "status": "", "outputs": [], "problems": []}
    if not source.is_file():
        report["status"] = "no-source"
        report["problems"].append("図の文字のファイルがない")
        return report
    adapter = adapter_for(source)
    if adapter is None and not kind_ok:
        report["status"] = "unknown-kind"
        report["problems"].append("図の文字のファイルでも Markdown でもない")
        return report
    if figure is None:
        figure = source_stem(source, adapter)
    folders = [Path(out_dir)] if out_dir is not None else [source.parent]
    folders += [Path(p) for p in (search or [])]
    record = manifest = None
    for candidate in folders:
        try:
            found_manifest = Manifest.load(candidate)
        except ManifestError as e:
            report["problems"].append(str(e))
            continue
        found = found_manifest.record(figure)
        if found is not None and same_path(found_manifest.source_of(found), source):
            record, manifest = found, found_manifest
            break
    if record is None:
        report["status"] = "unrecorded"
        report["problems"].append("描いた記録がない（drawsmith render で描いていないか、出力が別のフォルダにある）")
        return report

    wanted = [f.lower() for f in formats] if formats else None
    entries = sorted(record["outputs"].items())
    if wanted is not None:
        entries = [(n, e) for n, e in entries if n.rsplit(".", 1)[-1].lower() in wanted]
        missing = [f for f in wanted if not any(n.lower().endswith("." + f) for n, _ in entries)]
        report["problems"] += [f"{f} の出力がない" for f in missing]
    for name, entry in entries:
        path = manifest.folder / name
        state = {"file": str(path), "current": manifest.is_current(record, entry), "intact": False, "opens": False, "problems": []}
        if path.is_file():
            state["intact"] = file_hash(path) == entry["hash"]
            why = opens(path)
            state["opens"] = why is None
            if why:
                state["problems"].append(why)
            # Only a current output is held to the source's numbers: an old one
            # differs by being old, and is reported as that.
            if state["current"] and adapter is not None and adapter.name == "chart" and path.suffix.lower() in (".xlsx", ".pptx"):
                mismatch = chart_data_mismatch(source, path)
                if mismatch:
                    state["problems"].append(mismatch)
        else:
            state["problems"].append("ファイルがない")
        if not state["current"]:
            state["problems"].append(STALE)
        if path.is_file() and not state["intact"]:
            state["problems"].append("描いたあとで書き換えられている")
        report["outputs"].append(state)
    if any(p != STALE for o in report["outputs"] for p in o["problems"]) or report["problems"]:
        status = "broken"
    elif any(o["problems"] for o in report["outputs"]):
        status = "stale"
    else:
        status = "ok"
    report["problems"] += [f"{Path(o['file']).name}: {p}" for o in report["outputs"] for p in o["problems"]]
    # What the drawing was warned about when it was drawn (overlaps, overflow...):
    # fresh and intact is not the same as readable. Text too small for where it
    # goes is judged again from the sizes recorded, against the destination and
    # smallest size last asked for (render --fit, --min-pt, --mode).
    keys = {entry.get("key") for name, entry in entries if manifest.is_current(record, entry)}
    seen: list[str] = []
    for key in keys:
        for warning in record.get("reports", {}).get(key, {}).get("warnings", []):
            if isinstance(warning, dict) and warning.get("message") and warning["message"] not in seen:
                seen.append(warning["message"])
        seen += [m for m in _too_small(record, key) if m not in seen]
    report["warnings"] = seen
    report["status"] = status
    report["ok"] = status == "ok" and bool(report["outputs"])
    return report


def _too_small(record: dict, key: str) -> list[str]:
    """The outputs whose text is too small where the figure was last asked to go."""
    from .fit import judge

    asked = record.get("asked")
    if not isinstance(asked, dict) or not isinstance(asked.get("fit"), str):
        return []
    measured = record.get("reports", {}).get(key, {}).get("fit", {}).get(asked["fit"], [])
    found = []
    for entry in measured if isinstance(measured, list) else []:
        try:
            judged = judge(entry, asked["fit"], asked.get("min_pt"), "直し方は、同じ指定で render したときの注意に出る", asked.get("mode") or "present")
        except (KeyError, TypeError, ValueError):
            continue
        if judged["status"] == "fail":
            asked_for = f"render --fit {asked['fit']}" + (f" --min-pt {asked['min_pt']:g}" if asked.get("min_pt") else "") + (" --mode read" if asked.get("mode") == "read" else "")
            found.append(f"{entry.get('file')}: {judged['message']}（{asked_for} で頼まれた貼り先）")
    return found


# ---------------------------------------------------------------- opening


def opens(path: Path) -> str | None:
    """Why the file cannot be read as its kind, or None."""
    suffix = path.suffix.lower()
    try:
        data = path.read_bytes()
    except OSError as e:
        return f"読めない（{e}）"
    if not data:
        return "空のファイル"
    if suffix == ".svg":
        from .guard import malformed

        why = malformed(data)
        if why:
            return f"SVG が XML として壊れている（{why}）"
        return None if re.search(rb"<svg\b", data[:4096]) else "SVG ではない"
    if suffix == ".png":
        return _png_problem(data, path)
    if suffix in (".xlsx", ".pptx"):
        return _package_problem(path, suffix)
    if suffix == ".drawio":
        from .guard import malformed

        why = malformed(data)
        return f"draw.io の XML が壊れている（{why}）" if why else None
    if suffix in (".md", ".json", ".mmd", ".puml", ".dot"):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return "UTF-8 として読めない"
    return None


_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def _png_problem(data: bytes, path: Path) -> str | None:
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG ではない"
    position, kinds, image = 8, [], b""
    header = None
    while position + 12 <= len(data):
        (length,) = struct.unpack(">I", data[position : position + 4])
        kind = data[position + 4 : position + 8]
        if position + 12 + length > len(data):
            return "PNG が途中で切れている"
        body = data[position + 8 : position + 8 + length]
        (crc,) = struct.unpack(">I", data[position + 8 + length : position + 12 + length])
        if zlib.crc32(kind + body) & 0xFFFFFFFF != crc:
            return f"PNG のチャンク {kind.decode('latin-1')} が壊れている"
        kinds.append(kind)
        if kind == b"IHDR" and length == 13:
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            image += body
        position += 12 + length
        if kind == b"IEND":
            break
    if not kinds or kinds[0] != b"IHDR" or header is None or b"IDAT" not in kinds or kinds[-1] != b"IEND":
        return "PNG の作りが足りない（IHDR・IDAT・IEND）"
    width, height, depth, colour, _, _, interlace = header
    try:
        pixels = zlib.decompress(image)
    except zlib.error as e:
        return f"PNG の画像のデータを展開できない（{e}）"
    if interlace == 0 and colour in _CHANNELS:
        row = 1 + (width * _CHANNELS[colour] * depth + 7) // 8
        if len(pixels) != row * height:
            return f"PNG の画像のデータの大きさが合わない（{len(pixels)} バイト、{row * height} バイトのはず）"
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(path) as picture:
            picture.load()
    except Exception as e:  # noqa: BLE001 - whatever the decoder says, it did not decode
        return f"PNG を画像として読めない（{type(e).__name__}: {e}）"
    return None


def _package_problem(path: Path, suffix: str) -> str | None:
    from .guard import malformed

    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            for name in names:
                if name.endswith((".xml", ".rels")):
                    why = malformed(z.read(name))
                    if why:
                        return f"{name} が XML として壊れている（{why}）"
            if suffix == ".xlsx":
                if "xl/workbook.xml" not in names or not any(re.match(r"xl/worksheets/sheet\d+\.xml$", n) for n in names):
                    return "Excel のブックの作りが足りない"
            elif "ppt/presentation.xml" not in names or not any(re.match(r"ppt/slides/slide\d+\.xml$", n) for n in names):
                return "PowerPoint の資料の作りが足りない"
    except (OSError, zipfile.BadZipFile) as e:
        return f"開けない（{e}）"
    # Read by the library of its kind when it is there (the parts alone do not
    # make a file a reader accepts).
    try:
        if suffix == ".xlsx":
            from openpyxl import load_workbook

            load_workbook(path).close()
        else:
            from pptx import Presentation

            Presentation(str(path))
    except ImportError:
        return None
    except Exception as e:  # noqa: BLE001 - whatever the reader says, it did not read
        return f"{'openpyxl' if suffix == '.xlsx' else 'python-pptx'} で読めない（{type(e).__name__}: {e}）"
    return None


# ---------------------------------------------------------------- chart data


def chart_data_mismatch(source: Path, path: Path) -> str | None:
    """Whether a workbook or deck holds the chart source's series names,
    categories and values (x and y for a scatter chart)."""
    from .chart import ChartError, parse

    try:
        chart = parse(source.read_text(encoding="utf-8"), str(source))
    except (ChartError, OSError, UnicodeDecodeError):
        return "図の文字のグラフを読めないので、データを照らし合わせられない"
    expected = {
        "names": [s.name or "" for s in chart.series],
        "x": [[p[0] for p in s.points] for s in chart.series] if chart.kind == "scatter" else None,
        "y": [[p[1] for p in s.points] for s in chart.series] if chart.kind == "scatter" else [list(s.values) for s in chart.series],
        "categories": None if chart.kind == "scatter" else list(chart.categories),
    }
    try:
        found = _workbook_data(path) if path.suffix.lower() == ".xlsx" else _deck_data(path)
    except Exception as e:  # noqa: BLE001 - any failure to read is a failure to match
        return f"データを読めない（{type(e).__name__}）"
    if found is None:
        return "グラフのデータが見つからない"
    for what, label in (("y", "値"), ("x", "横軸の値")):
        if expected[what] is not None and not _same_series(found.get(what), expected[what]):
            return f"中のグラフの{label}が、図の文字の値と違う（古いファイル？）"
    if expected["categories"] is not None and found.get("categories") is not None and found["categories"] != expected["categories"]:
        return "中のグラフの項目が、図の文字の categories と違う"
    names = found.get("names")
    # Only names the source gives are compared: an unnamed series is given one.
    if names is not None and (
        len(names) != len(expected["names"]) or any(e and names[i] != e for i, e in enumerate(expected["names"]))
    ):
        return "中のグラフの系列の名前が、図の文字の name と違う"
    return None


def _same_series(found, expected) -> bool:
    def same(a, b) -> bool:
        if a is None or b is None:
            return a is None and b is None
        return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))

    if found is None or len(found) != len(expected):
        return False
    return all(len(f) == len(e) and all(same(x, y) for x, y in zip(f, e)) for f, e in zip(found, expected))


def _workbook_data(path: Path) -> dict | None:
    """The first chart's series, read through its references into the sheet."""
    from openpyxl import load_workbook

    with zipfile.ZipFile(path) as z:
        charts = sorted(n for n in z.namelist() if re.match(r"xl/charts/chart\d+\.xml$", n))
        if not charts:
            return None
        xml = z.read(charts[0]).decode("utf-8")
    book = load_workbook(path, data_only=True)

    def cells(ref: str) -> list:
        sheet_name, area = ref.rsplit("!", 1)
        rows = book[sheet_name.strip("'")][area.replace("$", "")]
        if not isinstance(rows, tuple):
            return [rows.value]
        return [cell.value for row in rows for cell in (row if isinstance(row, tuple) else (row,))]

    def refs(tag: str) -> list[str]:
        return re.findall(rf"<(?:c:)?{tag}>\s*<(?:c:)?(?:numRef|strRef)>\s*<(?:c:)?f>([^<]+)</", xml)

    def numbers(values: list) -> list:
        return [None if v is None else float(v) for v in values]

    data: dict = {"y": [numbers(cells(r)) for r in refs("val") + refs("yVal")]}
    x_refs = refs("xVal")
    if x_refs:
        data["x"] = [numbers(cells(r)) for r in x_refs]
    cat_refs = refs("cat")
    if cat_refs:
        data["categories"] = [str(v) for v in cells(cat_refs[0])]
    names = [cells(r)[0] for r in refs("tx")]
    data["names"] = [str(n) for n in names] if names else None
    return data


def _deck_data(path: Path) -> dict | None:
    """The first chart's series, from the values cached in the deck."""
    with zipfile.ZipFile(path) as z:
        charts = sorted(n for n in z.namelist() if re.match(r"ppt/charts/chart\d+\.xml$", n))
        if not charts:
            return None
        xml = z.read(charts[0]).decode("utf-8")

    def points(block: str) -> list:
        count = re.search(r'<c:ptCount val="(\d+)"/>', block)
        values: list = [None] * (int(count.group(1)) if count else 0)
        for index, value in re.findall(r'<c:pt idx="(\d+)">\s*<c:v>([^<]*)</c:v>', block):
            values[int(index)] = value
        return values

    def numbers(values: list) -> list:
        return [None if v is None else float(v) for v in values]

    series = re.findall(r"<c:ser>(.*?)</c:ser>", xml, re.S)
    data: dict = {"y": [], "names": []}
    for block in series:
        y = re.search(r"<c:(?:val|yVal)>(.*?)</c:(?:val|yVal)>", block, re.S)
        data["y"].append(numbers(points(y.group(1))) if y else [])
        x = re.search(r"<c:xVal>(.*?)</c:xVal>", block, re.S)
        if x:
            data.setdefault("x", []).append(numbers(points(x.group(1))))
        cat = re.search(r"<c:cat>(.*?)</c:cat>", block, re.S)
        if cat and "categories" not in data:
            data["categories"] = [str(v) for v in points(cat.group(1))]
        name = re.search(r"<c:tx>.*?<c:v>([^<]*)</c:v>", block, re.S)
        data["names"].append(name.group(1) if name else "")
    return data

"""Command line: drawsmith render / plan / verify / show / patterns / capabilities / doctor / setup."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from .core import DEFAULT_FORMATS, DEFAULT_TIMEOUT, FONT_FAMILIES, Result, default_theme, plan, render_many

GALLERY_NAME = "figures.html"


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(prog="drawsmith", description="図の文字を SVG と PNG に描く")
    sub = parser.add_subparsers(dest="command", required=True)

    p_render = sub.add_parser("render", help="図の文字のファイルを描く")
    p_render.add_argument("files", nargs="+", type=Path, help="図の文字のファイル（.mmd .puml .dot .py .shapes.json .chart.json）、または図のブロックを含む .md")
    p_render.add_argument("--format", default=",".join(DEFAULT_FORMATS), help="出力形式をカンマ区切りで（既定: svg,png）。図形（.shapes.json）は drawio・pptx、グラフ（.chart.json）は pptx・xlsx、Graphviz は pptx（直せる箱と矢印のスライド）、Mermaid・PlantUML・matplotlib は pptx（図を絵として置いたスライド）も出せる")
    p_render.add_argument("--out", type=Path, help="出力先のフォルダ（既定: 図の文字と同じフォルダ）")
    p_render.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="1 つの図にかける時間の上限（秒）")
    p_render.add_argument(
        "--theme",
        metavar="THEME",
        help="default（色あり）、mono（白黒で印刷しても読める）、資料の .pptx・.potx（その資料のテーマの色とフォント）、"
        "または色を書いた .json。既定は環境変数 DRAWSMITH_THEME、なければ default",
    )
    p_render.add_argument(
        "--fit",
        choices=["slide", "page"],
        help="貼り先：slide（16:9 のスライド）、page（A4 縦の文書の本文）。そこに収めたときの本文の文字の大きさを出し、小さすぎれば注意にする",
    )
    p_render.add_argument(
        "--min-pt",
        type=float,
        help="--fit の貼り先で、本文の文字がこの大きさ（pt）より小さければ注意にする。既定はスライド 12、A4 の本文 8"
        "（--mode read ではスライド 10、A4 の本文 7）。発表用のスライドなら 18 など",
    )
    p_render.add_argument(
        "--mode",
        choices=["present", "read"],
        default="present",
        help="図の使い方：present（既定。人に見せる）、read（画面で拡大しながら読む解説用。"
        "合格の線を下げ〈スライド 10 pt、A4 7 pt〉、パターンの文字を既定で 12 pt にする）",
    )
    p_render.add_argument(
        "--png-scale",
        type=float,
        default=1.0,
        metavar="N",
        help="PNG を N 倍の大きさで描く（1〜4、既定 1。幅 1600 px 前後が N 倍になる）。SVG を貼れない先に、拡大して読む PNG を貼るとき",
    )
    p_render.add_argument(
        "--allow-script",
        action="store_true",
        help=".py（matplotlib のスクリプト）を描く。Python のコードとして動かすので、自分で書いたか中身を読んだものだけに付ける",
    )
    p_render.add_argument(
        "--input", action="append", default=[], type=Path, metavar="FILE",
        help=".py が読むファイル（何度でも）。箱の中で、スクリプトの隣に写して渡す。渡していないファイルは読めない",
    )
    p_render.add_argument(
        "--no-isolation", action="store_true",
        help=".py を箱なしで動かす（箱が使えない OS や、setup python の前）。スクリプトは中の見張りだけで動く",
    )
    p_render.add_argument("--strict", action="store_true", help="注意（重なり、小さすぎる文字など）が残っていても失敗として終える")
    p_render.add_argument(
        "--force",
        action="store_true",
        help="人が直したファイルや、この道具が作っていないファイルも上書きする（入力と、ほかの図の出力は上書きしない）",
    )
    p_render.add_argument("--no-cache", action="store_true", help="図の文字が変わっていなくても描き直す")
    p_render.add_argument("--open", action="store_true", help="描いた図を開く（2 枚以上なら一覧のページにして開く）")
    p_render.add_argument("--json", action="store_true", help="結果を JSON で出す")

    p_plan = sub.add_parser("plan", help="描かずに、読むものと書くものと、書けない理由を出す")
    p_plan.add_argument("files", nargs="+", type=Path)
    p_plan.add_argument("--format", default=",".join(DEFAULT_FORMATS))
    p_plan.add_argument("--out", type=Path)
    p_plan.add_argument("--theme", metavar="THEME")
    p_plan.add_argument("--force", action="store_true")
    p_plan.add_argument("--allow-script", action="store_true")
    p_plan.add_argument("--input", action="append", default=[], type=Path, metavar="FILE")
    p_plan.add_argument("--no-isolation", action="store_true")
    p_plan.add_argument("--json", action="store_true", help="結果を JSON で出す")

    p_verify = sub.add_parser("verify", help="描いた図が、いまの図の文字のもので、書き換えられておらず、開けて、データが合うかを調べる")
    p_verify.add_argument("files", nargs="+", type=Path, help="図の文字のファイル")
    p_verify.add_argument("--out", type=Path, help="出力のフォルダ（描いたときに --out を付けたなら同じもの）")
    p_verify.add_argument("--format", help="この形式の出力だけを調べる（カンマ区切り。例: png,pptx）。頼んだ形式の出力がなければ問題にする")
    p_verify.add_argument("--json", action="store_true", help="結果を JSON で出す")
    p_verify.add_argument("--strict", action="store_true", help="描いたときの注意（重なり、はみ出しなど）が残っていれば失敗にする")

    p_recover = sub.add_parser("recover", help="前の失敗で戻しきれていない出力を戻し、壊れた記録を直す")
    p_recover.add_argument("folders", nargs="+", type=Path, help="出力のフォルダ")

    p_capabilities = sub.add_parser("capabilities", help="エンジンと項目ごとに、どの出力形式で何ができるかを出す")
    p_capabilities.add_argument("--json", action="store_true", help="結果を JSON で出す")

    p_patterns = sub.add_parser("patterns", help="決まった形（パターン）の一覧と、その見本の図の文字を出す")
    p_patterns.add_argument("name", nargs="?", help="見本を出すパターン（sequence、flow など）")
    p_patterns.add_argument("--gallery", type=Path, help="全部の見本をこのフォルダに描き、一覧のページを作る")
    p_patterns.add_argument("--no-open", action="store_true", help="一覧のページを作るだけで開かない（出力が端末でないときは、付けなくても開かない）")

    p_show = sub.add_parser("show", help="図を一覧のページ（1 つの HTML）にまとめて開く")
    p_show.add_argument("files", nargs="+", type=Path, help="SVG・PNG、または図の文字のファイル（隣の SVG・PNG を使う）")
    p_show.add_argument("--out", type=Path, help=f"ページの保存先（既定: 最初の図と同じフォルダの {GALLERY_NAME}）")
    p_show.add_argument("--title", default="図", help="ページの見出し")
    p_show.add_argument("--no-open", action="store_true", help="作るだけで開かない")

    p_doctor = sub.add_parser("doctor", help="使えるエンジンを調べる")
    p_doctor.add_argument("--json", action="store_true", help="結果を JSON で出す")

    p_setup = sub.add_parser("setup", help="エンジンを入れる（mermaid、plantuml）")
    p_setup.add_argument("engines", nargs="+", choices=["mermaid", "plantuml", "python", "all"])
    p_setup.add_argument("--mermaid-package", help="npm install に渡すもの（版の指定や手元の .tgz。依存はレジストリから取る）。既定はレジストリの mermaid-cli 12")
    p_setup.add_argument("--plantuml-jar", help="手元の PlantUML の jar を入れる（ネットにつながない）")
    p_setup.add_argument("--plantuml-sha256", help="--plantuml-jar のハッシュ（確かめる）")
    p_setup.add_argument("--python-zip", help="箱で使う Python の配布物（python.org の埋め込み用の zip）を手元から入れる（ハッシュは固定した値で確かめる）")
    p_setup.add_argument("--python-wheels", help="numpy・matplotlib の wheel を置いたフォルダ。ネットにつながずに入れる（ハッシュは固定した値で確かめる）")

    args = parser.parse_args(argv)
    commands = {
        "render": _render,
        "plan": _plan,
        "verify": _verify,
        "capabilities": _capabilities,
        "patterns": _patterns,
        "recover": _recover,
        "show": _show,
        "doctor": _doctor,
        "setup": _setup,
    }
    return commands[args.command](args)


def _render(args: argparse.Namespace) -> int:
    formats = [f.strip().lower() for f in args.format.split(",") if f.strip()]
    results = render_many(
        args.files,
        formats=formats,
        out_dir=args.out,
        timeout=args.timeout,
        theme=args.theme or default_theme(),
        use_cache=not args.no_cache,
        fit=args.fit,
        force=args.force,
        min_pt=args.min_pt,
        allow_scripts=args.allow_script,
        script_inputs=args.input,
        isolated=not args.no_isolation,
        mode=args.mode,
        png_scale=args.png_scale,
    )
    ok = all(r.ok for r in results)
    if args.strict and any(r.warnings for r in results):
        ok = False  # a figure that draws but reads badly is not finished

    gallery = None
    if args.open:
        gallery = _open_results(results)

    def as_dict(r: Result) -> dict:
        data = r.to_dict()
        if args.strict and r.warnings:
            data["ok"] = False  # what the exit status says, per figure: an agent reads this one
            data["failed_by"] = "strict"
        return data

    if args.json:
        data = {"ok": ok, "results": [as_dict(r) for r in results]}
        if gallery:
            data["gallery"] = str(gallery)
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        for r in results:
            _print_result(r, strict=args.strict)
        if gallery:
            print(f"一覧  {gallery}")
    return 0 if ok else 1


def _open_results(results: list[Result]) -> Path | None:
    from .show import build_gallery

    images = [img for r in results for img in _shown_images(r)]
    if not images:
        return None
    if len(images) == 1:
        _open(images[0])
        return None
    gallery = build_gallery(images, images[0].parent.resolve() / GALLERY_NAME)
    _open(gallery)
    return gallery


def _shown_images(result: Result) -> list[Path]:
    # One picture per figure: the SVG if there is one, otherwise the PNG.
    outputs = [Path(p) for p in result.outputs if not p.endswith(".md")]
    svgs = [p for p in outputs if p.suffix == ".svg"]
    return svgs or [p for p in outputs if p.suffix == ".png"]


def _print_result(r: Result, strict: bool = False) -> None:
    if r.ok:
        names = ", ".join(Path(p).name for p in r.outputs)
        note = "、変更なし" if r.cached else ""
        if strict and r.warnings:
            # Drawn, but --strict fails it: the first word says what the exit status says.
            print(f"NG  {r.source} → {names}（{r.engine}{note}。注意 {len(r.warnings)} 件が残っているので --strict で失敗）")
        else:
            print(f"ok  {r.source} → {names}（{r.engine}{note}）")
        for size in r.fit:
            if size["status"] == "pass":  # a size too small, or unknown, is printed with the warnings
                print(f"大きさ  {size['file']}: {size['message']}")
    for d in r.errors:
        print(f"エラー  {d}")
    for d in r.warnings:
        print(f"注意  {d}")
    for d in r.notes:
        print(f"メモ  {d}")


def _plan(args: argparse.Namespace) -> int:
    formats = [f.strip().lower() for f in args.format.split(",") if f.strip()]
    the_plan = plan(
        args.files, formats=formats, out_dir=args.out, theme=args.theme or default_theme(), force=args.force,
        allow_scripts=args.allow_script, script_inputs=args.input, isolated=not args.no_isolation,
    )
    data = the_plan.to_dict()
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        for entry in data["sources"]:
            print(f"{'ok' if entry['ok'] else 'NG'}  {entry['source']}")
            for write in entry["writes"]:
                print(f"    書く  {write}")
            for error in entry["errors"]:
                print(f"    エラー  {error['message']}")
    return 0 if all(e["ok"] for e in data["sources"]) else 1


def _verify(args: argparse.Namespace) -> int:
    from .verify import verify

    formats = [f.strip().lower() for f in args.format.split(",") if f.strip()] if args.format else None
    reports = [verify(f, args.out, formats=formats) for f in args.files]
    if args.strict:
        for report in reports:
            if report.get("warnings"):
                report["ok"] = False
    if args.json:
        print(json.dumps({"ok": all(r["ok"] for r in reports), "results": reports}, ensure_ascii=False, indent=2))
    else:
        for report in reports:
            warned = report.get("warnings", [])
            state = ("出力は最新" if report["status"] == "ok" else report["status"]) + (f"、注意 {len(warned)} 件" if warned else "")
            if args.strict and warned:
                state += "が残っているので --strict で失敗"
            print(f"{'ok' if report['ok'] else 'NG'}  {report['source']}（{state}）")
            for problem in report["problems"]:
                print(f"    {problem}")
            for warning in warned:
                print(f"    注意  {warning}")
    return 0 if all(r["ok"] for r in reports) else 1


def _recover(args: argparse.Namespace) -> int:
    """Put back what a failed publish could not, and set a broken record right
    (its entries that are in shape kept, the original file kept beside it)."""
    from datetime import datetime

    from .manifest import NAME, Manifest, ManifestError, locked
    from .publish import recover

    status = 0
    for folder in args.folders:
        try:
            with locked(folder):
                for line in recover(folder):
                    print(f"戻した  {folder}: {line}")
                try:
                    Manifest.load(folder)
                except ManifestError:
                    kept, dropped = Manifest.salvage(folder)
                    aside = folder / f"{NAME}.broken-{datetime.now():%Y%m%d-%H%M%S}"
                    (folder / NAME).replace(aside)
                    kept.save()
                    print(f"直した  {folder / NAME}: 形の違う記録を外した（{'; '.join(dropped[:3])}）。元のファイルは {aside.name}")
        except (OSError, ManifestError) as e:
            print(f"エラー  {folder}: {e}")
            status = 1
    return status


def _capabilities(args: argparse.Namespace) -> int:
    from .capabilities import describe

    data = describe()
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    for name, engine in data["engines"].items():
        note = "  （コードを動かす。--allow-script が要り、箱の中で動かす）" if engine.get("runs_code") else ""
        print(f"{name:<11} {' '.join(engine['extensions']):<24} {', '.join(engine['formats'])}{note}")
    print("\nグラフの項目（yes: そのまま / otherwise: 別の形で示す / no: 使えない）")
    for option, by_format in data["chart"]["options"].items():
        print(f"  {option:<11} " + "  ".join(f"{fmt}={state}" for fmt, state in by_format.items()))
    for key, note in data["otherwise"].items():
        print(f"  {key}: {note}")
    return 0


def _patterns(args: argparse.Namespace) -> int:
    """The catalogue of patterns; one pattern's example source; or all examples drawn on one page."""
    from .patterns.catalog import PATTERNS, PURPOSE, example_path

    if args.gallery:
        return _pattern_gallery(args.gallery, args.no_open)
    if args.name:
        if args.name not in PATTERNS:
            print(f"エラー  パターン「{args.name}」はない（{', '.join(PATTERNS)}）")
            return 1
        # The example as it is: copy it into a .shapes.json and change what it says.
        print(example_path(args.name).read_text(encoding="utf-8"), end="")
        return 0
    width = max(len(name) for name in PATTERNS)
    for name in PATTERNS:
        print(f"{name:<{width}}  {PURPOSE[name]}")
    print("\n見本の図の文字: drawsmith patterns <名前>　　全部の見本を描いて見る: drawsmith patterns --gallery <フォルダ>")
    return 0


def _pattern_gallery(folder: Path, no_open: bool) -> int:
    from .core import render_many
    from .patterns.catalog import PATTERNS, example_path
    from .show import build_gallery

    folder.mkdir(parents=True, exist_ok=True)
    sources = []
    for name in PATTERNS:
        text = example_path(name).read_text(encoding="utf-8")
        target = folder / f"{name}.shapes.json"
        if target.exists() and target.read_text(encoding="utf-8") != text:
            print(f"エラー  {target}: 別の中身のファイルがすでにある（空のフォルダを指定する）")
            return 1
        target.write_text(text, encoding="utf-8")
        sources.append(target)
    from .environment import find_browser

    # A PNG of each too, where a browser can draw one: an agent looks at pictures, not pages.
    formats = ["svg", "png"] if find_browser() is not None else ["svg"]
    status = 0
    images, pictures = [], []
    for result in render_many(sources, formats=formats):
        for error in result.errors:
            print(f"エラー  {error}")
            status = 1
        images += [Path(p) for p in result.outputs if p.endswith(".svg")]
        pictures += [Path(p) for p in result.outputs if p.endswith(".png")]
    out = (folder / GALLERY_NAME).resolve()
    build_gallery(images, out, title="パターンの見本")
    print(f"一覧  {out}")
    for picture in pictures:
        print(f"PNG  {picture}")
    if not no_open and sys.stdout.isatty():
        # Run by an agent (output not a terminal), opening a browser tab each time helps no one.
        _open(out)
    return status


def _show(args: argparse.Namespace) -> int:
    from .show import build_gallery, image_for

    images = []
    status = 0
    for f in args.files:
        image = image_for(f)
        if image is None:
            print(f"エラー  {f}: 見せる図がない（いまの図の文字から描いた .svg / .png がない。描き直す）")
            status = 1
        else:
            images.append(image)
    if not images:
        return 1
    out = (args.out or images[0].parent / GALLERY_NAME).resolve()
    build_gallery(images, out, title=args.title)
    print(f"一覧  {out}")
    if not args.no_open:
        _open(out)
    return status


def _doctor(args: argparse.Namespace) -> int:
    from .adapters import ADAPTERS
    from .environment import first_installed_font, installed_font_families

    engines = []
    for adapter in ADAPTERS:
        missing = adapter.missing()
        engines.append(
            {
                "engine": adapter.name,
                "extensions": list(adapter.extensions),
                "available": missing is None,
                "hint": missing,
                "details": adapter.details() if missing is None else None,
            }
        )
    fonts = {
        "candidates": list(FONT_FAMILIES),
        "first_installed": first_installed_font(FONT_FAMILIES),
        "listed": installed_font_families() is not None,
    }

    if args.json:
        print(json.dumps({"engines": engines, "fonts": fonts}, ensure_ascii=False, indent=2))
    else:
        for e in engines:
            state = "使える" if e["available"] else f"使えない — {e['hint']}"
            print(f"{e['engine']:<11} {' '.join(e['extensions']):<24} {state}")
            if e["details"]:
                print(f"{'':<11} {e['details']}")
        installed = fonts["first_installed"] or ("見つからない" if fonts["listed"] else "調べられない")
        print(f"フォント    候補 {', '.join(FONT_FAMILIES)}（入っている最初のもの: {installed}）")
    return 0 if all(e["available"] for e in engines) else 1


def _setup(args: argparse.Namespace) -> int:
    from .install import SETUPS, SetupError

    names = list(SETUPS) if "all" in args.engines else list(dict.fromkeys(args.engines))
    if "all" in args.engines and sys.platform != "win32":
        names.remove("python")  # the box is Windows only for now
    status = 0
    options = {
        "mermaid": {"package": args.mermaid_package},
        "plantuml": {"jar": args.plantuml_jar, "sha256": args.plantuml_sha256},
        "python": {"zip_path": args.python_zip, "wheels": args.python_wheels},
    }
    for name in names:
        try:
            SETUPS[name](log=print, **options[name])
        except SetupError as e:
            print(f"エラー  {name}: {e}")
            status = 1
        except OSError as e:
            print(f"エラー  {name}: {e}")
            status = 1
    return status


def _open(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - opening the user's own output file
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


if __name__ == "__main__":
    sys.exit(main())

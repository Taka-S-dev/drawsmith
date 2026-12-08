"""The promises again, along the lines a third review found untested:
undoing a failed publish failing too, the record failing alone, names that
differ only in case, number styles across axes and formats, data a script
reads, folders copied with their sources, and what "opens" and "matches" mean.
"""

import json
import os
import shutil
import struct
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest import mock

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.chart import ChartAdapter
from drawsmith.adapters.mpl import MatplotlibAdapter
from drawsmith.manifest import NAME
from drawsmith.show import image_for
from drawsmith.verify import chart_data_mismatch, opens, verify

try:
    import openpyxl  # noqa: F401

    HAVE_OPENPYXL = True
except ImportError:
    HAVE_OPENPYXL = False
try:
    import pptx  # noqa: F401

    HAVE_PPTX = True
except ImportError:
    HAVE_PPTX = False


def box(text: str) -> str:
    return json.dumps({"items": [{"type": "rect", "x": 0, "y": 0, "text": text}]})


class FailedUndoTest(TempDirCase):
    def test_old_files_are_kept_and_can_be_put_back(self):
        from drawsmith import publish

        src = self.write("item.shapes.json", box("OLD"))
        self.assertTrue(render(src, formats=["svg", "drawio"]).ok)
        old = (self.dir / "item.drawio").read_bytes()
        self.write("item.shapes.json", box("NEW"))
        real = publish._move
        target = self.dir / "item.drawio"

        def stuck(source, dest):
            if Path(dest) == target:  # placing the new file and putting the old one back both fail
                raise PermissionError("held open by another program")
            real(source, dest)

        with mock.patch.object(publish, "_move", stuck):
            result = render(src, formats=["svg", "drawio"], use_cache=False)
        self.assertEqual(result.errors[0].code, "PUBLISH_INCOMPLETE")
        self.assertNotIn("戻した（", result.errors[0].message)  # it must not claim what it did not do
        kept = publish.pending_recoveries(self.dir)
        self.assertEqual(len(kept), 1)
        self.assertEqual((kept[0] / ".previous" / "item.drawio").read_bytes(), old)

        refused = render(src, formats=["svg"], use_cache=False)
        self.assertEqual(refused.errors[0].code, "RECOVERY_PENDING")

        publish.recover(self.dir)
        self.assertEqual((self.dir / "item.drawio").read_bytes(), old)
        self.assertEqual(publish.pending_recoveries(self.dir), [])
        self.assertTrue(render(src, formats=["svg", "drawio"], use_cache=False).ok)

    def test_a_planted_note_cannot_touch_other_files(self):
        from drawsmith import publish

        outside = self.dir / "outside.txt"
        outside.write_text("keep me", encoding="utf-8")
        folder = self.dir / "work"
        staging = folder / ".drawsmith-planted"
        (staging / ".previous").mkdir(parents=True)
        (staging / ".previous" / "x.txt").write_text("attacker", encoding="utf-8")
        for note in (
            {"restore": [str(outside)], "remove": []},
            {"restore": [], "remove": [str(outside)]},
            {"restore": ["../outside.txt"], "remove": []},
            {"restore": [{"backup": str(staging / ".previous" / "x.txt"), "target": str(outside)}], "remove": []},
        ):
            (staging / publish.RECOVERY).write_text(json.dumps(note), encoding="utf-8")
            with self.assertRaises(OSError):
                publish.recover(folder)
            self.assertEqual(outside.read_text(encoding="utf-8"), "keep me")

    @unittest.skipUnless(os.name == "nt", "ジャンクションは Windows")
    def test_a_junction_cannot_bring_files_from_elsewhere(self):
        import subprocess

        from drawsmith import publish

        elsewhere = self.dir / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "x.txt").write_text("not yours", encoding="utf-8")
        folder = self.dir / "work"
        staging = folder / ".drawsmith-planted"
        staging.mkdir(parents=True)
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(staging / ".previous"), str(elsewhere)], capture_output=True)
        if made.returncode != 0:
            self.skipTest("ジャンクションを作れない")
        (staging / publish.RECOVERY).write_text(json.dumps({"restore": ["x.txt"], "remove": []}), encoding="utf-8")
        with self.assertRaises(OSError):
            publish.recover(folder)
        self.assertEqual((elsewhere / "x.txt").read_text(encoding="utf-8"), "not yours")
        self.assertFalse((folder / "x.txt").exists())

    def test_record_failing_alone_changes_nothing(self):
        from drawsmith import publish

        src = self.write("item.shapes.json", box("OLD"))
        self.assertTrue(render(src, formats=["svg"]).ok)
        record_before = (self.dir / NAME).read_bytes()
        svg_before = (self.dir / "item.svg").read_bytes()
        self.write("item.shapes.json", box("NEW"))
        real = publish._move

        def record_fails(source, dest):
            if Path(dest).name == NAME and Path(source).parent.name != ".previous":
                raise OSError("disk full")
            real(source, dest)

        with mock.patch.object(publish, "_move", record_fails):
            result = render(src, formats=["svg"], use_cache=False)
        self.assertEqual(result.errors[0].code, "PUBLISH_FAILED")
        self.assertEqual((self.dir / "item.svg").read_bytes(), svg_before)
        self.assertEqual((self.dir / NAME).read_bytes(), record_before)


@unittest.skipUnless(os.name == "nt", "大文字と小文字を区別しないのは Windows")
class CaseTest(TempDirCase):
    def test_names_differing_in_case_have_one_owner(self):
        (self.dir / "a").mkdir()
        (self.dir / "b").mkdir()
        out = self.dir / "out"
        first = self.write("a/ITEM.shapes.json", box("FIRST"))
        second = self.write("b/item.shapes.json", box("SECOND"))
        self.assertTrue(render(first, formats=["svg"], out_dir=out).ok)
        result = render(second, formats=["svg"], out_dir=out, force=True)
        self.assertEqual(result.errors[0].code, "OUTPUT_COLLISION")
        self.assertIn("FIRST", (out / "ITEM.svg").read_text(encoding="utf-8"))


@unittest.skipIf(ChartAdapter().missing() or not HAVE_OPENPYXL or not HAVE_PPTX, "matplotlib・openpyxl・python-pptx がない")
class NumberStyleAcrossFormatsTest(TempDirCase):
    """Every axis, every format: no value shown as zero or in another unit."""

    def shown_in_excel(self, value: float, number_format: str) -> str:
        """What Excel shows for a value under a format (the parts this tool writes)."""
        percent = number_format.endswith("%")
        shown = value * 100 if percent else value
        core = number_format.rstrip("%")
        if "E+" in core:
            places = len(core.split(".")[1].split("E")[0]) if "." in core else 0
            text = f"{shown:.{places}E}"
        else:
            places = len(core.split(".")[1]) if "." in core else 0
            text = f"{shown:,.{places}f}"
        return text + ("%" if percent else "")

    def check(self, name: str, data: dict, cells: list[str], percent: bool = False) -> None:
        from openpyxl import load_workbook

        src = self.write(f"{name}.chart.json", json.dumps(data))
        result = render(src, formats=["svg", "xlsx", "pptx"])
        self.assertTrue(result.ok, result.errors)
        self.assertNotIn("VALUES_SHOWN_AS_ZERO", [w.code for w in result.warnings])
        sheet = load_workbook(self.dir / f"{name}.xlsx")["データ"]
        for cell in cells:
            value, number_format = sheet[cell].value, sheet[cell].number_format
            shown = self.shown_in_excel(value, number_format)
            self.assertNotRegex(shown.replace(",", ""), r"^-?0(\.0+)?%?$", (name, cell, value, number_format))
            self.assertEqual(number_format.endswith("%"), percent, (name, cell, number_format))

    def test_small_values(self):
        self.check("tiny", {"categories": ["A", "B"], "series": [{"values": [0.00012, 0.00024]}]}, ["B2", "B3"])

    def test_small_percentages_in_scientific_notation(self):
        # No Office format is both scientific and a percentage: shown as
        # fractions in every format, and said in a note.
        data = {"categories": ["A", "B"], "series": [{"values": [1.23456e-8, 2.34567e-8]}], "number": {"percent": True}}
        self.check("percent", data, ["B2", "B3"], percent=False)
        result = render(self.dir / "percent.chart.json", formats=["svg"])
        self.assertIn("PERCENT_AS_FRACTION", [n.code for n in result.notes])
        self.assertNotIn("%<", (self.dir / "percent.svg").read_text(encoding="utf-8"))

    def test_axis_ticks_are_not_rounded_into_repeats(self):
        # Values 1 and 2 get ticks 0.5 apart: a format with no decimals showed 0, 1, 1, 2, 2.
        small = self.write("small.chart.json", json.dumps({"categories": ["A", "B"], "series": [{"values": [1, 2]}]}))
        large = self.write("large.chart.json", json.dumps({"categories": ["A", "B"], "series": [{"values": [1000, 250000]}]}))
        for src, expected in ((small, "General"), (large, "#,##0")):
            self.assertTrue(render(src, formats=["pptx"]).ok)
            with zipfile.ZipFile(src.with_name(src.name.replace(".chart.json", ".pptx"))) as z:
                xml = z.read(next(n for n in z.namelist() if n.startswith("ppt/charts/chart"))).decode("utf-8")
            value_axis = xml[xml.index("<c:valAx>") :]
            self.assertIn(f'formatCode="{expected}"', value_axis, src.name)

    def test_only_formats_office_accepts(self):
        # Excel was seen to refuse "0.00E+00%", "0.00%E+00" and "0.00E+00\\%"
        # (the workbook does not open); these shapes it accepts.
        import re

        from openpyxl import load_workbook

        cases = {
            "a": {"categories": ["A", "B"], "series": [{"values": [1, 2]}]},
            "b": {"categories": ["A", "B"], "series": [{"values": [1.5, 1234.25]}]},
            "c": {"categories": ["A", "B"], "series": [{"values": [0.125, 0.5]}], "number": {"percent": True}},
            "d": {"categories": ["A", "B"], "series": [{"values": [1e-9, 3e-9]}], "number": {"percent": True}},
            "e": {"type": "scatter", "series": [{"points": [[1e-9, 1], [2e-9, 2]]}]},
        }
        allowed = re.compile(r"^(#,##0(\.0+)?%?|0\.0+E\+00)$")
        for name, data in cases.items():
            src = self.write(f"{name}.chart.json", json.dumps(data))
            self.assertTrue(render(src, formats=["xlsx"]).ok)
            sheet = load_workbook(self.dir / f"{name}.xlsx")["データ"]
            for cell in ("A2", "B2"):
                if isinstance(sheet[cell].value, (int, float)):
                    self.assertRegex(sheet[cell].number_format, allowed, (name, cell))

    def test_small_x_values_of_a_scatter_chart(self):
        data = {"type": "scatter", "series": [{"points": [[0.00012, 1], [0.00024, 2]]}]}
        self.check("tiny-x", data, ["A2", "A3", "B2"])

    def test_large_and_small_together(self):
        self.check("mixed", {"categories": ["A", "B"], "series": [{"values": [1234567.5, 0.0005]}]}, ["B2", "B3"])


@unittest.skipIf(MatplotlibAdapter().missing(), "matplotlib がない")
class DataReadByAScriptTest(TempDirCase):
    def test_changed_data_makes_the_figure_stale(self):
        self.write("data.txt", "1")
        src = self.write("plot.py", 'from pathlib import Path\nimport matplotlib.pyplot as plt\nv = float(Path("data.txt").read_text())\nplt.plot([v, v + 1])\n')
        self.assertTrue(render(src, formats=["svg"], allow_scripts=True, isolated=False).ok)
        self.assertTrue(verify(src)["ok"])
        self.write("data.txt", "100")
        report = verify(src)
        self.assertFalse(report["ok"])
        self.assertEqual(report["status"], "stale")
        self.assertIsNone(image_for(src))


class CopiedFolderTest(TempDirCase):
    def test_a_copy_works_on_its_own(self):
        (self.dir / "original").mkdir()
        src = self.write("original/item.shapes.json", box("Portable"))
        self.assertTrue(render(src, formats=["svg"]).ok)
        copy = self.dir / "copy"
        shutil.copytree(self.dir / "original", copy)
        copied = copy / "item.shapes.json"
        self.assertTrue(verify(copied)["ok"], verify(copied))
        self.assertTrue(render(copied, formats=["svg"]).ok)
        self.write("copy/item.shapes.json", box("Changed in the copy"))
        self.assertTrue(render(copied, formats=["svg"]).ok)  # its own outputs, not the original's
        self.assertIn("Portable", (self.dir / "original" / "item.svg").read_text(encoding="utf-8"))


class OpensTest(TempDirCase):
    def test_a_png_whose_image_data_does_not_decompress(self):
        def chunk(kind, body):
            return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

        data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + chunk(b"IDAT", b"not zlib") + chunk(b"IEND", b"")
        path = self.dir / "bad.png"
        path.write_bytes(data)
        self.assertIsNotNone(opens(path))

    @unittest.skipIf(not HAVE_OPENPYXL, "openpyxl がない")
    def test_a_zip_with_the_right_names_is_not_a_workbook(self):
        path = self.dir / "bad.xlsx"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("xl/workbook.xml", "<wrong/>")
            z.writestr("xl/worksheets/sheet1.xml", "<wrong/>")
        self.assertIsNotNone(opens(path))


@unittest.skipIf(ChartAdapter().missing() or not HAVE_OPENPYXL, "matplotlib か openpyxl がない")
class MatchesTest(TempDirCase):
    def test_scatter_x_values_are_compared(self):
        from openpyxl import load_workbook

        src = self.write("s.chart.json", json.dumps({"type": "scatter", "series": [{"name": "S", "points": [[1, 17], [2, 83]]}]}))
        self.assertTrue(render(src, formats=["xlsx"]).ok)
        self.assertIsNone(chart_data_mismatch(src, self.dir / "s.xlsx"))
        book = load_workbook(self.dir / "s.xlsx")
        book["データ"]["A2"] = 999
        book.save(self.dir / "s.xlsx")
        self.assertIn("横軸", chart_data_mismatch(src, self.dir / "s.xlsx"))

    def test_names_and_categories_are_compared(self):
        from openpyxl import load_workbook

        src = self.write("b.chart.json", json.dumps({"categories": ["A", "B"], "series": [{"name": "売上", "values": [1, 2]}]}))
        self.assertTrue(render(src, formats=["xlsx"]).ok)
        book = load_workbook(self.dir / "b.xlsx")
        book["データ"]["A2"] = "Z"
        book.save(self.dir / "b.xlsx")
        self.assertIn("項目", chart_data_mismatch(src, self.dir / "b.xlsx"))


class BrokenRecordTest(TempDirCase):
    def test_reported_and_repaired_keeping_the_original(self):
        from drawsmith.cli import main

        src = self.write("item.shapes.json", box("Box"))
        self.assertTrue(render(src, formats=["svg"]).ok)
        (self.dir / NAME).write_text(json.dumps({"version": 1, "figures": {"item": []}}), encoding="utf-8")
        result = render(src, formats=["svg"])
        self.assertEqual(result.errors[0].code, "RECORD_UNREADABLE")
        self.assertIn("drawsmith recover", result.errors[0].message)
        self.assertEqual(main(["recover", str(self.dir)]), 0)
        self.assertTrue(list(self.dir.glob(NAME + ".broken-*")))
        self.assertTrue(render(src, formats=["svg"], force=True).ok)


class MarkdownTest(TempDirCase):
    def test_code_is_left_alone_and_reference_links_follow(self):
        (self.dir / "source").mkdir()
        text = (
            '```python\nexample = "[guide](guide.md)"\n```\n\n'
            "Inline `[g](guide.md)` and [real](guide.md).\n\n"
            "[Guide][ref]\n\n[ref]: guide.md\n\n```shapes\n" + box("Box") + "\n```\n"
        )
        doc = self.write("source/report.md", text)
        self.assertTrue(render(doc, formats=["svg"], out_dir=self.dir / "out").ok)
        rendered = (self.dir / "out" / "report.rendered.md").read_text(encoding="utf-8")
        self.assertIn('example = "[guide](guide.md)"', rendered)
        self.assertIn("`[g](guide.md)`", rendered)
        self.assertIn("[real](../source/guide.md)", rendered)
        self.assertIn("[ref]: ../source/guide.md", rendered)

    def test_verify_follows_a_document(self):
        doc = self.write("report.md", "```shapes\n" + box("Box") + "\n```\n")
        self.assertTrue(render(doc, formats=["svg"]).ok)
        report = verify(doc)
        self.assertTrue(report["ok"], report)
        self.write("report.md", "```shapes\n" + box("Changed") + "\n```\n")
        self.assertFalse(verify(doc)["ok"])


class VerifyScopeTest(TempDirCase):
    def test_only_the_formats_asked_for(self):
        src = self.write("item.shapes.json", box("OLD"))
        render(src, formats=["svg"])
        self.write("item.shapes.json", box("NEW"))
        with mock.patch("drawsmith.adapters.shapes.svg_to_png", side_effect=lambda s, p, *a, **k: p.write_bytes(_tiny_png())):
            self.assertTrue(render(src, formats=["png"]).ok)
        self.assertTrue(verify(src, formats=["png"])["ok"])
        self.assertFalse(verify(src)["ok"])  # the old SVG is still there, and stale
        self.assertFalse(verify(src, formats=["png", "pptx"])["ok"])  # pptx was never made


def _tiny_png() -> bytes:
    """A valid 1x1 grey PNG, built here so its checksums are right."""

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"\x00\x80")) + chunk(b"IEND", b"")


class VerifyWarningsTest(TempDirCase):
    """Fresh and intact is not readable: verify says what the drawing was warned
    about when it was drawn, and --strict fails on it."""

    def test_warnings_drawn_with_come_back_and_strict_fails(self):
        import contextlib
        import io

        from drawsmith.cli import main

        crowded = json.dumps({"items": [{"id": "a", "type": "rect", "x": 0, "y": 0, "w": 60, "text": "とても長い文字が箱からはみ出す"}]}, ensure_ascii=False)
        src = self.write("図.shapes.json", crowded)
        self.assertTrue(render(src, formats=["svg"]).warnings)
        report = verify(src)
        self.assertTrue(report["ok"])
        self.assertEqual(len(report["warnings"]), 1)
        self.assertIn("はみ出す", report["warnings"][0])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["verify", str(src)]), 0)
            self.assertEqual(main(["verify", str(src), "--strict"]), 1)
        self.assertIn("注意 1 件", out.getvalue())

    def test_render_strict_fails_the_figure_itself(self):
        # The whole run failed while each figure said ok: an agent reading
        # results[].ok handed the figure over.
        import contextlib
        import io

        from drawsmith.cli import main

        crowded = json.dumps({"items": [{"id": "a", "type": "rect", "x": 0, "y": 0, "w": 60, "text": "とても長い文字が箱からはみ出す"}]}, ensure_ascii=False)
        src = self.write("図.shapes.json", crowded)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["render", str(src), "--format", "svg", "--strict", "--json"]), 1)
        data = json.loads(out.getvalue())
        self.assertFalse(data["ok"])
        self.assertFalse(data["results"][0]["ok"])
        self.assertEqual(data["results"][0]["failed_by"], "strict")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["render", str(src), "--format", "svg", "--strict"]), 1)
        self.assertTrue(out.getvalue().startswith("NG  "), out.getvalue())

    def test_text_too_small_where_it_was_asked_to_go_fails_strict(self):
        # A figure that failed render --fit ... --strict must not pass verify --strict,
        # even when the --fit came on a drawing taken from the cache.
        steps = {"pattern": "steps", "steps": [{"text": f"手順 {i}", "detail": "説明の文がここに入る"} for i in range(1, 8)]}
        src = self.write("手順.shapes.json", json.dumps(steps, ensure_ascii=False))
        render(src, formats=["svg"])
        self.assertEqual(verify(src)["warnings"], [])
        again = render(src, formats=["svg"], fit="slide", min_pt=40)
        self.assertTrue(again.cached)
        [message] = verify(src)["warnings"]
        self.assertIn("40 pt より小さく", message)
        self.assertIn("render --fit slide --min-pt 40", message)
        render(src, formats=["svg"], fit="slide", min_pt=6)  # asked again, more loosely
        self.assertEqual(verify(src)["warnings"], [])

    def test_options_that_would_do_nothing_say_so(self):
        src = self.write("図.shapes.json", box("受付"))
        result = render(src, formats=["svg"], min_pt=18)  # nothing measured without --fit
        self.assertEqual(result.errors[0].code, "BAD_VALUE")
        self.assertIn("--fit", result.errors[0].message)
        self.assertIn("出力形式がない", render(src, formats=[]).errors[0].message)
        result = render(src, formats=["jpg"])
        self.assertIn("この図で出せるのは svg, png, drawio, pptx", result.errors[0].message)

    def test_a_clean_drawing_has_none(self):
        src = self.write("箱.shapes.json", box("受付"))
        render(src, formats=["svg"])
        self.assertEqual(verify(src)["warnings"], [])


if __name__ == "__main__":
    unittest.main()

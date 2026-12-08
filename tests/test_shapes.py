import json
import re
import unittest

from helpers import TempDirCase

from drawsmith import render
from drawsmith.environment import find_browser
from drawsmith.shapes import ShapesError, build, item_lines, text_width


def doc(*items, **extra) -> str:
    return json.dumps({"items": list(items), **extra}, ensure_ascii=False, indent=2)


def warnings_of(text: str) -> list[str]:
    return [d.message for d in build(text, "図.shapes.json").warnings]


class TextWidthTest(unittest.TestCase):
    def test_full_width_is_one_em(self):
        self.assertEqual(text_width("日本語", 10), 30)

    def test_half_width_is_narrower(self):
        self.assertLess(text_width("abc", 10), 30)


class ItemLinesTest(unittest.TestCase):
    def test_lines_of_items(self):
        text = '{\n  "items": [\n    {"type": "rect"},\n\n    {"type": "text",\n     "x": 1}\n  ]\n}'
        self.assertEqual(item_lines(text), [3, 5])

    def test_ignores_nested_and_strings(self):
        text = '{"canvas": {"items": [{}]},\n "items": [\n  {"text": "{ [ ]"},\n  {"at": {"below": "a"}}\n]}'
        self.assertEqual(item_lines(text), [3, 4])


class ErrorsTest(unittest.TestCase):
    def check_error(self, text: str, line: int | None, fragment: str):
        with self.assertRaises(ShapesError) as ctx:
            build(text, "図.shapes.json")
        d = ctx.exception.diagnostics[0]
        self.assertEqual(d.line, line)
        self.assertIn(fragment, d.message)

    def test_bad_json(self):
        self.check_error('{\n  "items": [\n    {"type": "rect",}\n  ]\n}', 3, "JSON")

    def test_not_items(self):
        self.check_error("[]", 1, "items")

    def test_unknown_type(self):
        self.check_error(doc({"type": "rect", "x": 0, "y": 0}, {"type": "star"}), 8, "type")

    def test_duplicate_id(self):
        self.check_error(doc({"id": "a", "type": "rect", "x": 0, "y": 0}, {"id": "a", "type": "rect", "x": 0, "y": 0}), 9, "重なっている")

    def test_unknown_reference(self):
        self.check_error(doc({"id": "a", "type": "rect", "x": 0, "y": 0}, {"type": "arrow", "from": "a", "to": "b"}), 9, "'b'")

    def test_no_position(self):
        self.check_error(doc({"type": "rect", "text": "x"}), 3, "置き場所")

    def test_cycle(self):
        self.check_error(
            doc({"id": "a", "type": "rect", "at": {"below": "b"}}, {"id": "b", "type": "rect", "at": {"below": "a"}}),
            3,
            "たどれない",
        )

    def test_unsafe_path_data(self):
        self.check_error(doc({"type": "path", "d": "M 0 0 <script>"}), 3, "パス")

    def test_bad_style(self):
        self.check_error(doc({"type": "rect", "x": 0, "y": 0, "style": "neon"}), 3, "style")


class LayoutTest(unittest.TestCase):
    def test_relative_placement(self):
        text = doc(
            {"id": "a", "type": "rect", "x": 0, "y": 0, "w": 100, "h": 40},
            {"id": "b", "type": "rect", "at": {"right_of": "a", "gap": 50}, "w": 100, "h": 40},
            {"id": "c", "type": "rect", "at": {"below": "b"}, "w": 100, "h": 40},
        )
        svg = build(text, "f").svg
        self.assertIn('<rect x="150.0" y="0.0" width="100.0" height="40.0"', svg)
        self.assertIn(f'<rect x="150.0" y="{40 + 48:.1f}"', svg)

    def test_box_grows_with_text(self):
        svg = build(doc({"type": "rect", "x": 0, "y": 0, "text": "とても長い説明の文字がここに入る"}), "f").svg
        self.assertIn('width="252.0"', svg)  # 16 characters * 14 + 2 * 14 padding

    def test_auto_canvas_has_padding(self):
        d = build(doc({"type": "rect", "x": 0, "y": 0, "w": 100, "h": 50}), "f")
        self.assertEqual((d.width, d.height), (140, 90))

    def test_text_is_escaped(self):
        svg = build(doc({"type": "rect", "x": 0, "y": 0, "text": "<b>&</b>"}), "f").svg
        self.assertIn("&lt;b&gt;&amp;&lt;/b&gt;", svg)
        self.assertNotIn("<b>", svg)

    def test_colors_cannot_load_anything(self):
        # Refused as a colour before anything is drawn: drawn black instead, the mistake would go unnoticed.
        with self.assertRaises(ShapesError) as caught:
            build(doc({"type": "rect", "x": 0, "y": 0, "fill": "url(http://x/y)"}), "f")
        self.assertEqual(caught.exception.diagnostics[0].code, "BAD_VALUE")

    def test_colours_as_svg_writes_them(self):
        svg = build(doc({"type": "rect", "x": 0, "y": 0, "fill": "red", "stroke": "#0f0", "color": "rgb(0, 0, 255)"}), "f").svg
        self.assertIn('fill="#FF0000"', svg)
        self.assertIn('stroke="#00FF00"', svg)

    def test_values_are_checked(self):
        for item in ({"bold": "false"}, {"anchor": "centre"}, {"dashed": 1}, {"color": "reddish"}):
            with self.assertRaises(ShapesError, msg=item):
                build(doc({"type": "text", "x": 0, "y": 0, "text": "a", **item}), "f")

    def test_box_width_and_dashed(self):
        svg = build(doc({"type": "rect", "x": 0, "y": 0, "text": "a", "width": 3, "dashed": True}), "f").svg
        self.assertIn('stroke-width="3.0"', svg)
        self.assertIn("stroke-dasharray", svg)

    def test_smooth_path(self):
        svg = build(doc({"type": "path", "points": [[0, 0], [50, 20], [100, 0]], "smooth": True}), "f").svg
        self.assertIn(" C ", svg)

    def test_nested_frames(self):
        text = doc(
            {"id": "a", "type": "rect", "x": 0, "y": 0, "w": 100, "h": 40},
            {"id": "b", "type": "rect", "x": 200, "y": 0, "w": 100, "h": 40},
            {"type": "frame", "contains": ["a", "b"], "label": "外", "padding": 10},
            {"type": "frame", "contains": ["b"], "label": "内"},
        )
        d = build(text, "f")
        svg = d.svg
        # The outer frame is drawn first, so its fill does not cover the inner one.
        self.assertLess(svg.index(">外<"), svg.index(">内<"))
        rects = re.findall(r'<rect x="([-\d.]+)" y="([-\d.]+)" width="([\d.]+)" height="([\d.]+)" rx="6"', svg)
        (ox, oy, ow, oh), (ix, iy, iw, ih) = [tuple(map(float, r)) for r in rects]
        self.assertTrue(ox < ix and oy < iy and ox + ow > ix + iw and oy + oh > iy + ih)
        self.assertEqual(d.warnings, [])

    def test_mono_theme_has_no_colour(self):
        svg = build(doc({"type": "rect", "x": 0, "y": 0, "style": "primary"}), "f", theme="mono").svg
        self.assertNotIn("#1A73E8", svg)


class WarningsTest(unittest.TestCase):
    def test_parts_a_pattern_made_are_named_by_what_they_say(self):
        # Their ids start with "_" and items[N] is written nowhere: a frame is
        # named by what it holds, a line by its ends' text, wrapped text whole.
        text = doc(
            {"type": "rect", "id": "_a", "text": "プライベート\nサブネット", "x": 0, "y": 0, "w": 200, "h": 60},
            {"type": "rect", "id": "_b", "text": "アプリ", "x": 0, "y": 200, "w": 200, "h": 60},
            {"type": "rect", "id": "_c", "text": "DB", "x": 300, "y": 200, "w": 100, "h": 60},
            {"type": "frame", "id": "_f", "contains": ["_b", "_c"]},
            {"type": "text", "text": "注記", "x": -30, "y": 180},
            {"type": "arrow", "from": "_a", "to": "_c"},
            {"type": "text", "text": "線の上の文字", "x": 220, "y": 130},
        )
        found = "\n".join(warnings_of(text))
        self.assertIn("「アプリ」「DB」を囲む囲みの線にかかっている", found)
        self.assertIn("「プライベートサブネット」 → 「DB」", found)
        self.assertNotIn("items[", found)
        self.assertNotIn("_c", found)

    def test_text_does_not_fit(self):
        self.assertTrue(any("はみ出す" in w for w in warnings_of(doc({"type": "rect", "x": 0, "y": 0, "w": 40, "text": "長い長い文字"}))))

    def test_diamond_sized_for_text(self):
        self.assertEqual(warnings_of(doc({"type": "diamond", "x": 0, "y": 0, "text": "在庫はあるか？"})), [])

    def test_boxes_overlap(self):
        text = doc({"id": "a", "type": "rect", "x": 0, "y": 0, "w": 100, "h": 50}, {"id": "b", "type": "rect", "x": 50, "y": 20, "w": 100, "h": 50})
        self.assertTrue(any("重なっている" in w for w in warnings_of(text)))

    def test_arrow_through_box(self):
        text = doc(
            {"id": "a", "type": "rect", "x": 0, "y": 0},
            {"id": "m", "type": "rect", "x": 150, "y": 0},
            {"id": "b", "type": "rect", "x": 300, "y": 0},
            {"type": "arrow", "from": "a", "to": "b"},
        )
        self.assertTrue(any("上を通っている" in w for w in warnings_of(text)))

    def test_elbow_goes_around_nothing_when_clear(self):
        text = doc(
            {"id": "a", "type": "rect", "x": 0, "y": 0},
            {"id": "b", "type": "rect", "x": 200, "y": 120},
            {"type": "arrow", "from": "a", "to": "b", "route": "elbow", "label": "はい"},
        )
        self.assertEqual(warnings_of(text), [])

    def test_text_on_frame_border(self):
        text = doc(
            {"id": "a", "type": "rect", "x": 0, "y": 0},
            {"type": "frame", "contains": ["a"], "label": "囲み"},
            {"type": "text", "x": 60, "y": 54, "text": "線の上の文字"},
        )
        self.assertTrue(any("線にかかっている" in w for w in warnings_of(text)))

    def test_stranger_inside_frame(self):
        text = doc(
            {"id": "a", "type": "rect", "x": 0, "y": 0},
            {"id": "b", "type": "rect", "x": 0, "y": 60, "w": 30, "h": 20},
            {"type": "frame", "contains": ["a"], "padding": 40},
        )
        self.assertTrue(any("囲む指定のない箱" in w for w in warnings_of(text)))

    def test_outside_fixed_canvas(self):
        text = doc({"type": "rect", "x": 0, "y": 0, "w": 300}, canvas={"width": 200, "height": 100})
        self.assertTrue(any("canvas" in w for w in warnings_of(text)))

    def test_a_mistyped_box_id_names_the_one_meant(self):
        text = doc({"id": "api", "type": "rect", "x": 0, "y": 0, "text": "API"},
                   {"id": "web", "type": "rect", "x": 200, "y": 0, "text": "画面"},
                   {"type": "arrow", "from": "web", "to": "apl"})
        with self.assertRaises(ShapesError) as caught:
            build(text, "図.shapes.json")
        self.assertIn("'apl' という箱がない（「api」のことなら直す）", caught.exception.diagnostics[0].message)

    def test_a_wider_box_below_is_drawn_whole_in_a_fixed_size(self):
        # Centred under a narrower box, the wider one reaches left of x = 0; it fits the
        # size, so the view starts where it does instead of cutting it off.
        for extra in ({"canvas": {"width": 600, "height": 400}}, {"size": [12, 6]}):
            with self.subTest(extra=extra):
                d = build(doc(
                    {"id": "q", "type": "diamond", "x": 0, "y": 0, "w": 300, "h": 120, "text": "在庫がある？"},
                    {"id": "b", "type": "rect", "at": {"below": "q"}, "w": 420, "text": "取り寄せる"},
                    **extra,
                ), "図.shapes.json")
                self.assertEqual([w.message for w in d.warnings], [])
                vx, vy, vw, vh = d.layout["view"]
                self.assertEqual((vx, vy), (-60, 0))
                self.assertIn('viewBox="-60.0 0.0', d.svg)

    def test_content_larger_than_the_size_still_warns_and_starts_at_0(self):
        d = build(doc({"type": "rect", "x": -50, "y": 0, "w": 300}, canvas={"width": 200, "height": 100}), "図.shapes.json")
        self.assertTrue(any("canvas" in w.message for w in d.warnings))
        self.assertEqual(d.layout["view"][:2], (0.0, 0.0))


class ShapesRenderTest(TempDirCase):
    def test_svg_only_needs_no_browser(self):
        src = self.write("構成.shapes.json", doc({"type": "rect", "x": 0, "y": 0, "text": "箱"}))
        result = render(src, formats=["svg"])
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.engine, "shapes")
        self.assertTrue((self.dir / "構成.svg").is_file())  # not 構成.shapes.svg

    def test_warning_line(self):
        src = self.write("図.shapes.json", doc({"type": "rect", "x": 0, "y": 0, "w": 30, "text": "長い長い文字"}))
        result = render(src, formats=["svg"])
        self.assertTrue(result.ok)
        self.assertEqual(result.warnings[0].line, 3)

    @unittest.skipIf(find_browser() is None, "ブラウザがない")
    def test_png(self):
        src = self.write("図.shapes.json", doc({"type": "rect", "x": 0, "y": 0, "text": "箱"}))
        result = render(src)
        self.assertTrue(result.ok, result.errors)
        png = (self.dir / "図.png").read_bytes()
        self.assertTrue(png.startswith(b"\x89PNG"))



class FreehandChecksTest(unittest.TestCase):
    BOX = {"id": "db", "type": "rect", "x": 0, "y": 0, "w": 120, "h": 60, "text": "注文 DB"}

    def test_circle_around_a_box_is_fine(self):
        circle = {"type": "path", "closed": True, "smooth": True,
                  "points": [[-20, -15], [60, -25], [140, -15], [150, 30], [140, 75], [60, 85], [-20, 75], [-30, 30]]}
        self.assertEqual(warnings_of(doc(self.BOX, circle)), [])

    def test_line_through_box_text(self):
        line = {"type": "path", "points": [[0, 30], [120, 30]]}
        self.assertTrue(any("箱「db」の文字" in w for w in warnings_of(doc(self.BOX, line))))

    def test_line_through_free_text_and_label(self):
        text = {"type": "text", "x": 300, "y": 100, "text": "ここが遅い"}
        wave = {"type": "path", "smooth": True, "points": [[290, 90], [330, 110], [370, 95]]}
        self.assertTrue(any("文字「ここが遅い」" in w for w in warnings_of(doc(self.BOX, text, wave))))

    def test_curve_is_followed_not_its_control_points(self):
        # The control polygon runs through the text (y = -90), but the curve itself
        # peaks at y = 0.25 * 200 + 0.75 * -90 = -17.5, well below it.
        text = {"type": "text", "x": 40, "y": -90, "text": "文字"}
        curve = {"type": "path", "d": "M 0 200 C 40 -90 60 -90 100 200"}
        self.assertEqual(warnings_of(doc(text, curve)), [])
        through = {"type": "path", "d": "M 0 -90 C 30 -90 70 -90 100 -90"}
        self.assertTrue(warnings_of(doc(text, through)))

    def test_filled_shape_hides_box(self):
        cloud = {"type": "path", "closed": True, "fill": "#EEEEEE", "points": [[50, 20], [200, 20], [200, 120], [50, 120]]}
        self.assertTrue(any("隠している" in w for w in warnings_of(doc(self.BOX, cloud))))

    def test_text_written_after_a_filled_shape_is_on_top(self):
        cloud = {"type": "path", "closed": True, "fill": "#EEEEEE", "points": [[300, 0], [500, 0], [500, 100], [300, 100]]}
        label = {"type": "text", "x": 400, "y": 50, "text": "外部", "anchor": "middle"}
        self.assertEqual(warnings_of(doc(cloud, label)), [])
        self.assertTrue(any("隠している" in w for w in warnings_of(doc(label, cloud))))

    def test_thick_line_not_cut_at_edge(self):
        d = build(doc({"type": "path", "points": [[0, 0], [100, 0]], "width": 20}), "f")
        self.assertGreaterEqual(d.height, 20 + 2 * 20)  # the stroke, plus the canvas padding

    def test_shorthand_curves_reflect(self):
        from drawsmith.shapes import _path_bounds

        [(_, y0, _, y1)] = _path_bounds("M 0 0 C 0 -50 100 -50 100 0 S 200 50 200 0")
        self.assertLess(y0, -30)
        self.assertGreater(y1, 30)  # the S curve mirrors the first one below the line



@unittest.skipIf(find_browser() is None, "ブラウザがない")
class SmallFigurePngTest(TempDirCase):
    def test_low_figure_is_drawn_whole(self):
        # Headless Chrome drew only the top band of a figure about 130 px high.
        try:
            from matplotlib.image import imread
        except ImportError:
            self.skipTest("PNG を読む matplotlib がない")
        src = self.write(
            "低い図.shapes.json",
            doc(
                {"type": "rect", "x": 0, "y": 0, "w": 360, "h": 20, "fill": "#FFFFFF"},
                {"type": "rect", "x": 0, "y": 60, "w": 360, "h": 30, "fill": "#000000", "stroke": "#000000"},
            ),
        )
        result = render(src, formats=["png"])
        self.assertTrue(result.ok, result.errors)
        pixels = imread(str(self.dir / "低い図.png"))
        height, width = pixels.shape[:2]
        # The black bar sits in the lower part of the figure; it must be there.
        bottom = pixels[int(height * 0.72), width // 2][:3]
        self.assertLess(float(bottom.max()), 0.2)



class MetricsTest(unittest.TestCase):
    def test_estimate_forced(self):
        import os
        from unittest import mock

        from drawsmith import metrics

        metrics.measurer_for.cache_clear()
        try:
            with mock.patch.dict(os.environ, {"DRAWSMITH_TEXT_METRICS": "estimate"}):
                self.assertIsNone(metrics.measurer_for(("Yu Gothic", "Meiryo")))
        finally:
            metrics.measurer_for.cache_clear()

    def test_real_font_is_measured(self):
        from drawsmith import metrics

        measurer = metrics.measurer_for(("Yu Gothic", "Meiryo", "Noto Sans CJK JP", "Noto Sans JP"))
        if measurer is None:
            self.skipTest("Pillow か日本語のフォントがない")
        # Full-width text is one em either way; wide Latin capitals are wider than the estimate.
        self.assertAlmostEqual(measurer.width("日本語", 14), 42, delta=1)
        self.assertGreater(measurer.width("WWWWWW", 14), metrics.estimate_width("WWWWWW", 14))

    def test_box_fits_measured_text(self):
        from drawsmith import metrics

        fonts = ("Yu Gothic", "Meiryo", "Noto Sans CJK JP", "Noto Sans JP")
        measurer = metrics.measurer_for(fonts)
        if measurer is None:
            self.skipTest("Pillow か日本語のフォントがない")
        svg = build(doc({"type": "rect", "x": 0, "y": 0, "text": "WWWWWWWWWW"}), "f", fonts=fonts).svg
        width = float(re.search(r'<rect x="0.0" y="0.0" width="([\d.]+)"', svg).group(1))
        self.assertGreaterEqual(width, measurer.width("WWWWWWWWWW", 14) + 2 * 14 - 0.5)


if __name__ == "__main__":
    unittest.main()

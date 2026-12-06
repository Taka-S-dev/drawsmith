import unittest

from helpers import TempDirCase

from drawsmith import render, render_many
from drawsmith.adapters.plantuml import PlantUmlAdapter, _parse_stderr

SEQ = "@startuml\nAlice -> Bob : こんにちは\nBob --> Alice : 返事\n@enduml\n"


class ParseStderrTest(unittest.TestCase):
    def test_syntax_error(self):
        [d] = _parse_stderr("ERROR\n2\nSyntax Error? (Assumed diagram type: sequence)\nError line 3 in standard input\n", "図.puml")
        self.assertEqual(d.line, 3)
        self.assertEqual(d.message, "Syntax Error? (Assumed diagram type: sequence)")

    def test_no_error(self):
        self.assertEqual(_parse_stderr("", "図.puml"), [])
        self.assertEqual(_parse_stderr("some log line\n", "図.puml"), [])


@unittest.skipIf(PlantUmlAdapter().missing(), "PlantUML がない（drawsmith setup plantuml）")
class PlantUmlRenderTest(TempDirCase):
    def test_svg_and_png(self):
        src = self.write("やりとり.puml", SEQ)
        result = render(src)
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.engine, "plantuml")
        svg = (self.dir / "やりとり.svg").read_text(encoding="utf-8")
        self.assertIn("こんにちは", svg)
        self.assertTrue((self.dir / "やりとり.png").read_bytes().startswith(b"\x89PNG"))

    def test_syntax_error_line(self):
        src = self.write("図.puml", "@startuml\nAlice -> Bob : hi\nthis is wrong (\n@enduml\n")
        result = render(src)
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].line, 3)
        self.assertFalse((self.dir / "図.svg").exists())

    def test_include_blocked(self):
        self.write("secret.txt", "Alice -> Bob : secret\n")
        src = self.write("図.puml", "@startuml\n!include secret.txt\n@enduml\n")
        result = render(src)
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].line, 2)
        self.assertIn("include", result.errors[0].message)

    def test_batch_keeps_order(self):
        a = self.write("a.puml", SEQ)
        b = self.write("b.puml", "@startuml\nthis is wrong (\n@enduml\n")
        c = self.write("c.puml", SEQ)
        results = render_many([a, b, c], formats=["svg"])
        self.assertEqual([r.ok for r in results], [True, False, True])


if __name__ == "__main__":
    unittest.main()

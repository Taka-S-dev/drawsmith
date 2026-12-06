import unittest

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.markdown import extract

DOC = """# 説明

```dot
digraph { a -> b }
```

コード（描かない）:

```python
print("x")
```

~~~graphviz
digraph {
  c ->
}
~~~
"""


class ExtractTest(TempDirCase):
    def test_blocks(self):
        src = self.write("説明.md", DOC)
        document = extract(src)
        self.assertFalse((self.dir / "説明.figures").exists())  # reading writes nothing
        self.assertEqual([b.language for b in document.blocks], ["dot", "graphviz"])
        self.assertEqual([b.fence_line for b in document.blocks], [3, 13])
        self.assertEqual(document.blocks[0].path, self.dir / "説明.figures" / "説明-1.dot")
        self.assertEqual(document.blocks[0].body, "digraph { a -> b }\n")

    def test_unclosed_fence_ignored(self):
        src = self.write("説明.md", "```mermaid\nflowchart TD\n")
        self.assertEqual(extract(src).blocks, [])


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
class MarkdownRenderTest(TempDirCase):
    def test_errors_point_at_markdown_lines(self):
        src = self.write("説明.md", DOC)
        result = render(src, formats=["svg"])
        self.assertFalse(result.ok)
        [error] = result.errors
        self.assertEqual(error.file, str(src))
        self.assertEqual(error.line, 16)  # the closing brace after "c ->"
        self.assertIn("2 番目の図", error.message)

    def test_rendered_copy(self):
        src = self.write("説明.md", DOC.replace("  c ->\n", "  c -> d\n"))
        result = render(src, formats=["svg"])
        self.assertTrue(result.ok, result.errors)
        rendered = (self.dir / "説明.rendered.md").read_text(encoding="utf-8")
        self.assertIn("![図 1](説明.figures/説明-1.svg)", rendered)
        self.assertIn("![図 2](説明.figures/説明-2.svg)", rendered)
        self.assertIn('print("x")', rendered)  # other code blocks stay as they are
        self.assertEqual(result.outputs[0], str(self.dir / "説明.rendered.md"))

    def test_failed_block_left_as_code(self):
        src = self.write("説明.md", DOC)
        render(src, formats=["svg"])
        rendered = (self.dir / "説明.rendered.md").read_text(encoding="utf-8")
        self.assertIn("~~~graphviz", rendered)
        self.assertNotIn("説明-2.svg", rendered)

    def test_unchanged_block_keeps_file(self):
        src = self.write("説明.md", DOC.replace("  c ->\n", "  c -> d\n"))
        render(src, formats=["svg"])
        first = self.dir / "説明.figures" / "説明-1.dot"
        self.assertEqual(first.read_text(encoding="utf-8"), "digraph { a -> b }\n")
        mtime = first.stat().st_mtime_ns
        render(src, formats=["svg"])
        self.assertEqual(first.stat().st_mtime_ns, mtime)

    def test_no_blocks(self):
        src = self.write("説明.md", "# 図なし\n")
        result = render(src)
        self.assertTrue(result.ok)
        self.assertIn("図のブロックがない", result.warnings[0].message)


if __name__ == "__main__":
    unittest.main()

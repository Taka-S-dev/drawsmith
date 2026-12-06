"""The last check on every SVG: nothing in it may load or run anything when it is opened.

Each engine is already kept off the network and away from other files while it
draws. This looks at the result instead of the source, so it holds even for a
way of writing a diagram that the per-engine checks did not think of.

Only markup is examined (tags, processing instructions and <style> contents),
never the text a diagram shows: a label that says "url(x)" or "online = 3" is fine.
"""

from __future__ import annotations

import re

_TAG = re.compile(rb"<[^>]*>", re.DOTALL)
_STYLE = re.compile(rb"<style\b[^>]*>(.*?)</style\s*>", re.IGNORECASE | re.DOTALL)

# Each pattern names something that makes a viewer fetch or run something.
_CHECKS = (
    (re.compile(rb"<\?xml-stylesheet", re.IGNORECASE), "外のスタイルシートを読む指定（xml-stylesheet）"),
    # No drawing needs entities, and they are the way into an XML parser
    # (external entities, entity expansion): the SVG is read as XML after this.
    (re.compile(rb"<!ENTITY", re.IGNORECASE), "実体の宣言（<!ENTITY>）"),
    (re.compile(rb"@import", re.IGNORECASE), "外のスタイルシートを読む指定（@import）"),
    (re.compile(rb"<script\b", re.IGNORECASE), "スクリプト（<script>）"),
    (re.compile(rb"<[^>]*\son[a-z]+\s*=", re.IGNORECASE), "スクリプトを動かす属性（on...=）"),
    (re.compile(rb"<foreignObject\b", re.IGNORECASE), "HTML の埋め込み（<foreignObject>）"),
)

# References are judged on their value, taken out and tidied first (quotes,
# spaces, character references), not by a pattern that could match part of it.
# A well-formed SVG is read as XML, element by element and attribute by
# attribute, so a second href on one element, or a url( left open, cannot hide
# behind the first; a malformed one is refused anyway, and is still looked at
# with patterns that cover every attribute.
_HREF_ELEMENTS = {"image", "use", "feimage"}
_HREF_IN_TAG = re.compile(rb"<(image|use|feImage)\b([^>]*)>", re.IGNORECASE)
_HREF_ATTR = re.compile(rb"(?:^|\s)(?:[\w.-]+:)?href\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.IGNORECASE)


# A reference inside the drawing: "#" and an id, nothing else ("#&#35;x" or
# "# http://..." would be read by a viewer as an address).
_INTERNAL = re.compile(r"^#[A-Za-z_][\w.:-]*$")


def _value(raw, unescape: bool) -> str:
    """The reference as a viewer reads it. Character references are decoded
    once: by the XML parser for a well-formed SVG (unescape=False here, or
    "&amp;#35;" would become "#" though a viewer sees "&#35;"), and here only
    for raw markup the parser could not read."""
    import html

    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
    if unescape:
        text = html.unescape(text)
    text = text.strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    return text


def _inside(value: str, data_prefix: str) -> bool:
    return bool(_INTERNAL.match(value)) or value.lower().startswith(data_prefix)


def _urls_outside(text: str, unescape: bool) -> bool:
    """Whether any url( in the text points outside the drawing, or is left open."""
    lowered = text.lower()
    position = lowered.find("url(")
    while position >= 0:
        close = text.find(")", position + 4)
        if close < 0:
            return True  # left open: a CSS parser may still take the rest as the address
        if not _inside(_value(text[position + 4 : close], unescape), "data:"):
            return True
        position = lowered.find("url(", close)
    return False


def _href_outside(value: str, unescape: bool) -> bool:
    return not _inside(_value(value, unescape), "data:image/")


# A link (an href on anything but image/use/feImage) loads nothing when the
# drawing is opened, but runs or opens what it names when clicked: only web
# and mail addresses, or a place in the drawing, are let through.
# "javascript:", "file:", "data:" and a relative path (a file next to the SVG) are not.
_LINK_SCHEMES = ("http:", "https:", "mailto:")
_LINK_TAG = re.compile(rb"<([A-Za-z][\w:.-]*)\b([^>]*)>")


def _link_unsafe(value: str, unescape: bool) -> bool:
    text = _value(value, unescape)
    if text in ("", "#") or _INTERNAL.match(text):
        return False
    # Browsers drop tabs, newlines and control characters inside an address
    # ("java\tscript:"), so they are dropped before the scheme is read.
    compact = re.sub(r"[\x00-\x20]", "", text).lower()
    return not compact.startswith(_LINK_SCHEMES)


def _outside(svg: bytes) -> list[str]:
    import xml.etree.ElementTree as ET

    urls = hrefs = links = False
    try:
        root = ET.fromstring(svg) if b"<!ENTITY" not in svg else None
    except ET.ParseError:
        root = None
    if root is not None:
        for element in root.iter():
            if not isinstance(element.tag, str):
                continue
            name = element.tag.rsplit("}", 1)[-1].lower()
            for attribute, value in element.attrib.items():
                if _urls_outside(value, unescape=False):
                    urls = True
                if attribute.rsplit("}", 1)[-1].lower() != "href":
                    continue
                if name in _HREF_ELEMENTS:
                    hrefs = hrefs or _href_outside(value, unescape=False)
                else:
                    links = links or _link_unsafe(value, unescape=False)
            if name == "style" and _urls_outside("".join(element.itertext()), unescape=False):
                urls = True
    else:
        markup = _markup(svg).decode("utf-8", "replace")
        urls = _urls_outside(markup, unescape=True)
        for tag in _HREF_IN_TAG.finditer(svg):
            if any(_href_outside(m.group(1).decode("utf-8", "replace"), unescape=True) for m in _HREF_ATTR.finditer(tag.group(2))):
                hrefs = True
        for tag in _LINK_TAG.finditer(svg):
            if tag.group(1).lower() in (b"image", b"use", b"feimage"):
                continue
            if any(_link_unsafe(m.group(1).decode("utf-8", "replace"), unescape=True) for m in _HREF_ATTR.finditer(tag.group(2))):
                links = True
    found = []
    if urls:
        found.append("外のものを読む url(...)")
    if hrefs:
        found.append("外の画像やファイルを読む参照")
    if links:
        found.append("押すとスクリプトや手元のファイルを開くリンク（http・https・mailto 以外）")
    return found


def _markup(svg: bytes) -> bytes:
    parts = _TAG.findall(svg) + _STYLE.findall(svg)
    return b"\n".join(parts)


def malformed(svg: bytes) -> str | None:
    """Why the SVG is not well-formed XML, or None. A drawing that a viewer or
    Office refuses to open is not a drawing, whatever the engine said."""
    import xml.parsers.expat

    parser = xml.parsers.expat.ParserCreate()
    try:
        parser.Parse(svg, True)
    except xml.parsers.expat.ExpatError as e:
        return f"{xml.parsers.expat.ErrorString(e.code)}（{e.lineno} 行 {e.offset} 文字目）"
    return None


def problems(svg: bytes) -> list[str]:
    """What in this SVG would load or run something; empty when it is self-contained."""
    markup = _markup(svg)
    return [what for pattern, what in _CHECKS if pattern.search(markup)] + _outside(svg)

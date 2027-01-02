"""Shared sanitized Markdown-to-HTML renderer for feeds and EPUB exports.

The allow-list mirrors the frontend Markdown+DOMPurify pipeline so feed and
EPUB consumers get inert HTML (no scripts, event handlers, or javascript/data/
vbscript URLs). ``xhtml=True`` emits well-formed XHTML for EPUB chapters and
decodes HTML entities to XML-safe text.
"""

from __future__ import annotations

from html import escape as _html_escape
from html import unescape as _html_unescape
from html.parser import HTMLParser
from urllib.parse import urlparse
from xml.sax.saxutils import escape as _xml_escape

import markdown as md

_ALLOWED_TAGS = {
    "p",
    "br",
    "hr",
    "a",
    "img",
    "em",
    "strong",
    "code",
    "pre",
    "blockquote",
    "ul",
    "ol",
    "li",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "del",
    "sup",
    "sub",
    "span",
    "div",
}
# ``id``/``class`` are needed by the footnotes extension — the
# python-markdown footnotes renderer emits <sup id="fnref:1"> / <li id="fn:1">
# anchors plus ``class="footnote-ref|footnote-backref"`` styling hooks.
_ALLOWED_ATTRS = {"href", "src", "alt", "title", "target", "rel", "id", "class"}
_URL_ATTRS = {"href", "src"}
_UNSAFE_SCHEMES = ("javascript", "data", "vbscript")


def _xml_safe_text(value: str) -> str:
    """Drop XML-forbidden control/surrogate characters before XHTML output."""
    return "".join(
        ch
        for ch in value
        if ch in "\t\n\r" or 0x20 <= ord(ch) <= 0xD7FF or 0xE000 <= ord(ch) <= 0xFFFD or 0x10000 <= ord(ch) <= 0x10FFFF
    )


def _safe_attrs(attrs: list) -> list:
    """Keep only allowed attrs, dropping on* handlers and scriptable URLs."""
    allowed = []
    for k, v in attrs:
        if not isinstance(v, str):
            # HTMLParser yields None for valueless attributes such as <a title>;
            # downstream URL parsing/escaping expects a string.
            v = ""
        if k not in _ALLOWED_ATTRS or k.lower().startswith("on"):
            continue
        if k in _URL_ATTRS:
            # WHATWG URL parsers strip leading/trailing C0 controls/space and
            # remove tabs/newlines, so scheme validation must inspect the
            # normalized form or " javascript:" slips past urlparse().
            probe = "".join(ch for ch in v if ord(ch) >= 0x20 and ord(ch) != 0x7F).lstrip()
            scheme = urlparse(probe).scheme.lower()
            if scheme in _UNSAFE_SCHEMES:
                continue
        allowed.append((k, v))
    return allowed


class ContentSanitizer(HTMLParser):
    """Strip disallowed tags and unsafe attributes from rendered markdown.

    ``convert_charrefs=False`` keeps entity references intact for HTML feeds;
    in ``xhtml`` mode entities are decoded and re-escaped as XML-safe text so
    EPUB chapter documents stay well-formed XML.
    """

    _VOID_TAGS = frozenset({"br", "hr", "img"})
    _HTML_VOID_TAGS = frozenset(
        {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    )

    def __init__(self, site_url: str | None = None, *, xhtml: bool = False) -> None:
        super().__init__(convert_charrefs=False)
        self.out: list[str] = []
        self._stack: list[str] = []
        self._site_url = site_url.rstrip("/") if site_url else None
        self._xhtml = xhtml

    def _attrs(self, attrs: list) -> list:
        allowed = _safe_attrs(attrs)
        if not self._site_url:
            return allowed
        absolute = []
        for key, value in allowed:
            if key in _URL_ATTRS and value.startswith("/") and not value.startswith("//"):
                value = f"{self._site_url}{value}"
            absolute.append((key, value))
        return absolute

    def _attr_string(self, attrs: list) -> str:
        if self._xhtml:
            return "".join(
                f' {k}="{_xml_escape(_xml_safe_text(v), {"&": "&amp;", ">": "&gt;", '"': "&quot;"})}"' for k, v in attrs
            )
        return "".join(f' {k}="{_html_escape(v, quote=True)}"' for k, v in attrs)

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in _ALLOWED_TAGS:
            allowed = self._attrs(attrs)
            attr_str = self._attr_string(allowed)
            if tag in self._VOID_TAGS:
                if self._xhtml:
                    self.out.append(f"<{tag}{attr_str}/>")
                else:
                    self.out.append(f"<{tag}{attr_str}>")
                return
            self._stack.append(tag)
            self.out.append(f"<{tag}{attr_str}>")
        elif tag not in self._HTML_VOID_TAGS:
            # Void elements never get an end tag; pushing an empty placeholder
            # would make the next real close tag pop it and disappear.
            self._stack.append("")  # placeholder so a matching close tag is dropped

    def handle_endtag(self, tag: str) -> None:
        if not self._stack:
            return
        if tag in self._stack:
            while self._stack:
                opened = self._stack.pop()
                if opened:
                    self.out.append(f"</{opened}>")
                if opened == tag:
                    break
        else:
            # Unmatched close (e.g. after a dropped wrapper): consume one
            # placeholder so following tags stay aligned.
            opened = self._stack.pop()
            if opened:
                # Restore an accidentally popped allowed tag; only the
                # disallowed placeholder should be consumed here.
                self._stack.append(opened)

    def close(self) -> None:
        super().close()
        if self._xhtml:
            # XHTML/EPUB chapters must be well-formed even when a post contains
            # raw unclosed allowed tags.
            while self._stack:
                opened = self._stack.pop()
                if opened:
                    self.out.append(f"</{opened}>")

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        if tag in _ALLOWED_TAGS:
            allowed = self._attrs(attrs)
            attr_str = self._attr_string(allowed)
            self.out.append(f"<{tag}{attr_str}/>")

    def handle_data(self, data: str) -> None:
        # HTMLParser reports <script>/<style> CDATA bodies through handle_data
        # rather than as tags. Data from those dropped elements (or any literal
        # '<' text) must be escaped in HTML mode too, otherwise stripping the
        # wrapper tag would splice raw attacker-controlled tags into the feed.
        safe = _xml_safe_text(data)
        if self._xhtml:
            self.out.append(_xml_escape(safe, {"&": "&amp;"}))
        else:
            self.out.append(_html_escape(safe, quote=False))

    def handle_entityref(self, name: str) -> None:
        if self._xhtml:
            decoded = _html_unescape(f"&{name};")
            self.out.append(_xml_escape(_xml_safe_text(decoded), {"&": "&amp;"}))
        else:
            self.out.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._xhtml:
            decoded = _html_unescape(f"&#{name};")
            self.out.append(_xml_escape(_xml_safe_text(decoded), {"&": "&amp;"}))
        else:
            self.out.append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        pass

    def handle_pi(self, data: str) -> None:
        pass

    def handle_decl(self, decl: str) -> None:
        pass


def render_content_html(
    content: str,
    site_url: str | None = None,
    *,
    xhtml: bool = False,
) -> str:
    """Render a post's Markdown to sanitized HTML (or XHTML for EPUB)."""
    html = md.markdown(
        content,
        extensions=["fenced_code", "tables", "nl2br", "footnotes"],
        output_format="xhtml" if xhtml else "html",
    )
    sanitizer = ContentSanitizer(site_url, xhtml=xhtml)
    sanitizer.feed(html)
    sanitizer.close()
    return "".join(sanitizer.out)

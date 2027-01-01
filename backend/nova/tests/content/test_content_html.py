"""Sanitized Markdown-to-HTML rendering tests for feeds/EPUB."""

from app.services.content_html import render_content_html


def test_relative_href_and_src_are_absolutized():
    html = render_content_html(
        "[Other](/posts/other) [Frag](#fn:1) [Proto](//cdn.example/x) ![Img](/static/a.png)",
        "https://blog.example",
    )
    assert 'href="https://blog.example/posts/other"' in html
    assert 'href="#fn:1"' in html
    assert 'href="//cdn.example/x"' in html
    assert 'src="https://blog.example/static/a.png"' in html


def test_disallowed_void_tags_do_not_unbalance_closing_tags():
    html = render_content_html(
        '<div><input type="text"></div><p>a<meta charset="x"> b</p>',
        None,
        xhtml=True,
    )
    assert html.count("<div>") == html.count("</div>") == 1
    assert html.count("<p>") == html.count("</p>") == 1
    assert "input" not in html
    assert "meta" not in html

"""Tests for URL learning: HTML stripping, title/meta extraction, URL parsing."""

import re
import time

import pytest

from src.knowledge.url_learning import (
    _content_type_to_ext,
    _extract_html_title,
    _extract_meta_descriptions,
    _get_extension,
    _strip_html,
    _strip_html_regex,
)


# ---------------------------------------------------------------------------
# _strip_html — core HTML-to-text conversion
# ---------------------------------------------------------------------------

class TestStripHtml:
    def test_basic_paragraph(self):
        html = "<p>Hello world</p>"
        assert "Hello world" in _strip_html(html)

    def test_removes_script_and_style(self):
        html = (
            "<p>Before</p>"
            "<script>var x = 1;</script>"
            "<style>.foo { color: red; }</style>"
            "<p>After</p>"
        )
        text = _strip_html(html)
        assert "Before" in text
        assert "After" in text
        assert "var x" not in text
        assert "color: red" not in text

    def test_removes_nav_footer_header(self):
        html = (
            "<nav><a href='/'>Home</a><a href='/about'>About</a></nav>"
            "<main><p>Main content here</p></main>"
            "<footer><p>Copyright 2025</p></footer>"
        )
        text = _strip_html(html)
        assert "Main content" in text
        assert "Home" not in text
        assert "Copyright" not in text

    def test_removes_head_block(self):
        html = (
            "<html><head>"
            "<meta charset='utf-8'>"
            "<title>Page Title</title>"
            "<link rel='stylesheet' href='style.css'>"
            "</head><body><p>Body content</p></body></html>"
        )
        text = _strip_html(html)
        assert "Body content" in text
        assert "stylesheet" not in text

    def test_removes_html_comments(self):
        html = "<p>Before</p><!-- secret comment --><p>After</p>"
        text = _strip_html(html)
        assert "Before" in text
        assert "After" in text
        assert "secret comment" not in text

    def test_removes_form_elements(self):
        html = (
            "<p>Content</p>"
            "<form action='/submit'><input type='text'><button>Submit</button></form>"
            "<p>More content</p>"
        )
        text = _strip_html(html)
        assert "Content" in text
        assert "More content" in text
        assert "Submit" not in text

    def test_preserves_main_content(self):
        """When <main> exists, only its content should be extracted."""
        html = (
            "<div class='sidebar'>Sidebar junk</div>"
            "<main><h1>Title</h1><p>Important content</p></main>"
            "<div class='ads'>Buy stuff</div>"
        )
        text = _strip_html(html)
        assert "Important content" in text
        assert "Title" in text
        assert "Sidebar junk" not in text
        assert "Buy stuff" not in text

    def test_preserves_article_content_when_no_main(self):
        html = (
            "<div class='sidebar'>Sidebar</div>"
            "<article><p>Article content</p></article>"
            "<div class='ads'>Ad</div>"
        )
        text = _strip_html(html)
        assert "Article content" in text
        assert "Sidebar" not in text

    def test_headings_preserved(self):
        html = "<h1>Main Title</h1><p>Paragraph</p><h2>Subtitle</h2>"
        text = _strip_html(html)
        assert "Main Title" in text
        assert "Paragraph" in text
        assert "Subtitle" in text

    def test_table_cells_separated(self):
        html = "<table><tr><td>Cell 1</td><td>Cell 2</td></tr></table>"
        text = _strip_html(html)
        assert "Cell 1" in text
        assert "Cell 2" in text
        assert "|" in text

    def test_decodes_html_entities(self):
        html = "<p>Tom &amp; Jerry &lt;3&gt; &quot;friends&quot;</p>"
        text = _strip_html(html)
        assert "Tom & Jerry" in text
        assert '<3>' in text
        assert '"friends"' in text

    def test_decodes_numeric_entities(self):
        html = "<p>&#169; 2025 &#x2014; All rights</p>"
        text = _strip_html(html)
        assert "©" in text
        assert "—" in text

    def test_decodes_named_entities(self):
        html = "<p>Hello&nbsp;world&mdash;test&ndash;value&hellip;</p>"
        text = _strip_html(html)
        assert "Hello world" in text
        assert "—" in text
        assert "–" in text
        assert "…" in text

    def test_collapses_excessive_whitespace(self):
        html = "<p>Line 1</p>\n\n\n\n\n<p>Line 2</p>"
        text = _strip_html(html)
        assert "\n\n\n" not in text
        assert "Line 1" in text
        assert "Line 2" in text

    def test_section_boundaries_create_paragraphs(self):
        html = "<section><p>Section 1</p></section><section><p>Section 2</p></section>"
        text = _strip_html(html)
        assert "Section 1" in text
        assert "Section 2" in text
        # Should have separation between sections
        idx1 = text.index("Section 1")
        idx2 = text.index("Section 2")
        between = text[idx1 + len("Section 1"):idx2]
        assert "\n" in between

    def test_removes_noscript_and_svg(self):
        html = (
            "<p>Content</p>"
            "<noscript>Enable JavaScript</noscript>"
            "<svg><path d='M0 0'/></svg>"
            "<p>More</p>"
        )
        text = _strip_html(html)
        assert "Content" in text
        assert "More" in text
        assert "Enable JavaScript" not in text
        assert "path" not in text

    def test_removes_iframe(self):
        html = "<p>Before</p><iframe src='embed.html'>fallback</iframe><p>After</p>"
        text = _strip_html(html)
        assert "Before" in text
        assert "After" in text
        assert "fallback" not in text

    def test_no_catastrophic_backtracking_on_large_html(self):
        """Regression test: deeply nested divs must not cause regex hang."""
        # Build a large HTML document with deeply nested divs
        depth = 500
        inner = "<p>Deep content</p>"
        for i in range(depth):
            inner = f'<div class="level-{i}">{inner}</div>'
        html = f"<html><body>{inner}</body></html>"
        assert len(html) > 10000

        start = time.monotonic()
        text = _strip_html(html)
        elapsed = time.monotonic() - start

        assert "Deep content" in text
        assert elapsed < 5.0, f"_strip_html took {elapsed:.1f}s on nested HTML (should be <5s)"

    def test_no_backtracking_on_many_divs_with_classes(self):
        """Regression: divs with class names like 'sidebar', 'menu' must not hang."""
        blocks = []
        for i in range(100):
            blocks.append(f'<div class="menu-item-{i}"><span>Item {i}</span></div>')
        html = "<main><p>Main</p></main>" + "".join(blocks)

        start = time.monotonic()
        text = _strip_html(html)
        elapsed = time.monotonic() - start

        assert "Main" in text
        assert elapsed < 5.0, f"_strip_html took {elapsed:.1f}s (should be <5s)"

    def test_empty_html(self):
        assert _strip_html("") == ""

    def test_plain_text_passthrough(self):
        text = _strip_html("Just plain text, no HTML")
        assert text == "Just plain text, no HTML"

    def test_self_closing_tags_removed(self):
        html = '<p>Text</p><img src="photo.jpg"/><br/><input type="text"/>'
        text = _strip_html(html)
        assert "Text" in text
        assert "photo.jpg" not in text


# ---------------------------------------------------------------------------
# _strip_html_regex — regex fallback (directly tested for edge cases)
# ---------------------------------------------------------------------------

class TestStripHtmlRegex:
    """Test the regex fallback directly to ensure it handles edge cases."""

    def test_decodes_html_entities(self):
        html = "<p>Tom &amp; Jerry &lt;3&gt; &quot;friends&quot;</p>"
        text = _strip_html_regex(html)
        assert "Tom & Jerry" in text
        assert '<3>' in text
        assert '"friends"' in text

    def test_decodes_numeric_entities(self):
        html = "<p>&#169; 2025 &#x2014; All rights</p>"
        text = _strip_html_regex(html)
        assert "©" in text
        assert "—" in text

    def test_decodes_named_entities(self):
        html = "<p>Hello&nbsp;world&mdash;test&ndash;value&hellip;</p>"
        text = _strip_html_regex(html)
        assert "Hello world" in text
        assert "—" in text
        assert "–" in text
        assert "…" in text

    def test_table_cells_separated(self):
        html = "<table><tr><td>Cell 1</td><td>Cell 2</td></tr></table>"
        text = _strip_html_regex(html)
        assert "Cell 1" in text
        assert "Cell 2" in text
        assert "|" in text

    def test_section_boundaries(self):
        html = "<section><p>Section 1</p></section><section><p>Section 2</p></section>"
        text = _strip_html_regex(html)
        assert "Section 1" in text
        assert "Section 2" in text
        idx1 = text.index("Section 1")
        idx2 = text.index("Section 2")
        between = text[idx1 + len("Section 1"):idx2]
        assert "\n" in between

    def test_main_content_narrowing(self):
        html = (
            "<div class='sidebar'>Sidebar junk</div>"
            "<main><p>Important content</p></main>"
            "<div class='ads'>Buy stuff</div>"
        )
        text = _strip_html_regex(html)
        assert "Important content" in text
        assert "Sidebar junk" not in text

    def test_removes_nav_footer(self):
        html = (
            "<nav><a href='/'>Home</a></nav>"
            "<p>Main content</p>"
            "<footer><p>Copyright</p></footer>"
        )
        text = _strip_html_regex(html)
        assert "Main content" in text
        assert "Home" not in text
        assert "Copyright" not in text


# ---------------------------------------------------------------------------
# trafilatura integration — verify it handles realistic pages
# ---------------------------------------------------------------------------

class TestTrafilaturaIntegration:
    """Test that _strip_html uses trafilatura for realistic HTML pages."""

    def test_extracts_article_content(self):
        html = """<!DOCTYPE html><html><head><title>Test</title></head><body>
        <nav><a href="/">Home</a></nav>
        <main>
            <article>
                <h1>Important Article Title</h1>
                <p>This is a substantial article about machine control systems
                and positioning technology used in construction. The technology
                enables precise grading and excavation work on construction sites.</p>
                <p>The system uses GNSS receivers combined with inertial measurement
                units to achieve centimeter-level accuracy in real-time.</p>
            </article>
        </main>
        <footer><p>Copyright 2025</p></footer></body></html>"""
        text = _strip_html(html)
        assert "machine control" in text
        assert "GNSS receivers" in text
        assert "centimeter-level" in text

    def test_falls_back_on_minimal_html(self):
        """Very short HTML should still return content via regex fallback."""
        html = "<p>Short text</p>"
        text = _strip_html(html)
        assert "Short text" in text


# ---------------------------------------------------------------------------
# _extract_html_title
# ---------------------------------------------------------------------------

class TestExtractHtmlTitle:
    def test_basic_title(self):
        html = "<html><head><title>My Page</title></head><body></body></html>"
        assert _extract_html_title(html) == "My Page"

    def test_title_with_whitespace(self):
        html = "<title>  Spaced Title  </title>"
        assert _extract_html_title(html) == "Spaced Title"

    def test_no_title(self):
        html = "<html><head></head><body>No title here</body></html>"
        assert _extract_html_title(html) == ""

    def test_title_case_insensitive(self):
        html = "<TITLE>Upper Case</TITLE>"
        assert _extract_html_title(html) == "Upper Case"

    def test_multiline_title(self):
        html = "<title>\n  Multi\n  Line\n</title>"
        assert "Multi" in _extract_html_title(html)


# ---------------------------------------------------------------------------
# _extract_meta_descriptions
# ---------------------------------------------------------------------------

class TestExtractMetaDescriptions:
    def test_meta_description(self):
        html = '<meta name="description" content="A great page about things">'
        assert "A great page about things" in _extract_meta_descriptions(html)

    def test_og_description(self):
        html = '<meta property="og:description" content="Open Graph desc">'
        assert "Open Graph desc" in _extract_meta_descriptions(html)

    def test_content_first_format(self):
        html = '<meta content="Reversed order" name="description">'
        assert "Reversed order" in _extract_meta_descriptions(html)

    def test_both_descriptions(self):
        html = (
            '<meta name="description" content="Regular desc">'
            '<meta property="og:description" content="OG desc">'
        )
        result = _extract_meta_descriptions(html)
        assert "Regular desc" in result
        assert "OG desc" in result

    def test_no_meta(self):
        html = "<html><body>No meta</body></html>"
        assert _extract_meta_descriptions(html) == ""

    def test_empty_content(self):
        html = '<meta name="description" content="">'
        assert _extract_meta_descriptions(html) == ""

    def test_single_quotes(self):
        html = "<meta name='description' content='Single quoted'>"
        assert "Single quoted" in _extract_meta_descriptions(html)


# ---------------------------------------------------------------------------
# _get_extension
# ---------------------------------------------------------------------------

class TestGetExtension:
    def test_pdf(self):
        assert _get_extension("https://example.com/doc.pdf") == ".pdf"

    def test_markdown(self):
        assert _get_extension("https://example.com/readme.md") == ".md"

    def test_with_query_string(self):
        assert _get_extension("https://example.com/file.xlsx?token=abc") == ".xlsx"

    def test_with_fragment(self):
        assert _get_extension("https://example.com/page.html#section") == ".html"

    def test_no_extension(self):
        assert _get_extension("https://example.com/about") == ""

    def test_trailing_slash(self):
        assert _get_extension("https://example.com/about/") == ""

    def test_uppercase(self):
        assert _get_extension("https://example.com/DOC.PDF") == ".pdf"


# ---------------------------------------------------------------------------
# _content_type_to_ext
# ---------------------------------------------------------------------------

class TestContentTypeToExt:
    def test_pdf(self):
        assert _content_type_to_ext("application/pdf") == ".pdf"

    def test_pdf_with_charset(self):
        assert _content_type_to_ext("application/pdf; charset=utf-8") == ".pdf"

    def test_docx(self):
        ct = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        assert _content_type_to_ext(ct) == ".docx"

    def test_xlsx(self):
        ct = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        assert _content_type_to_ext(ct) == ".xlsx"

    def test_plain_text(self):
        assert _content_type_to_ext("text/plain") == ".txt"

    def test_markdown(self):
        assert _content_type_to_ext("text/markdown") == ".md"

    def test_json(self):
        assert _content_type_to_ext("application/json") == ".json"

    def test_unknown(self):
        assert _content_type_to_ext("application/octet-stream") == ""

    def test_html_not_mapped(self):
        # HTML is handled by _strip_html, not by document parser
        assert _content_type_to_ext("text/html") == ""


# ---------------------------------------------------------------------------
# Slack URL regex (from handlers.py)
# ---------------------------------------------------------------------------

class TestSlackUrlRegex:
    """Test the URL extraction regex used in _handle_learn_url."""

    URL_RE = re.compile(r"<?(?P<url>https?://[^\s>,|]+)>?")

    def test_plain_url(self):
        text = "learn from https://example.com/page"
        urls = self.URL_RE.findall(text)
        assert urls == ["https://example.com/page"]

    def test_slack_wrapped_url(self):
        text = "learn from <https://example.com/page>"
        urls = self.URL_RE.findall(text)
        assert "https://example.com/page" in urls

    def test_slack_url_with_display_text(self):
        """Slack formats links as <url|display_text>. The pipe must be excluded."""
        text = "learn from <https://example.com/about|https://example.com/about>"
        urls = self.URL_RE.findall(text)
        # Should get the URL part, not url|display
        assert urls[0] == "https://example.com/about"
        assert "|" not in urls[0]

    def test_comma_separated_urls(self):
        text = "learn from https://a.com/1, https://b.com/2"
        urls = self.URL_RE.findall(text)
        assert len(urls) == 2
        assert "https://a.com/1" in urls
        assert "https://b.com/2" in urls

    def test_multiple_slack_urls(self):
        text = "learn from <https://a.com|a.com> <https://b.com|b.com>"
        urls = self.URL_RE.findall(text)
        assert "https://a.com" in urls
        assert "https://b.com" in urls

    def test_url_with_path_and_query(self):
        text = "learn from https://example.com/path?q=search&lang=en"
        urls = self.URL_RE.findall(text)
        assert urls == ["https://example.com/path?q=search&lang=en"]

    def test_deduplication(self):
        """After regex extraction, duplicate URLs should be removable."""
        text = "<https://example.com|https://example.com>"
        urls = self.URL_RE.findall(text)
        deduped = list(dict.fromkeys(urls))
        assert len(deduped) == 1


# ---------------------------------------------------------------------------
# Realistic HTML page test
# ---------------------------------------------------------------------------

class TestRealisticHtml:
    REALISTIC_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <title>Terna Systems - About Us</title>
    <meta name="description" content="Terna Systems provides machine control solutions.">
    <meta property="og:description" content="Leading provider of positioning technology.">
    <link rel="stylesheet" href="/css/main.css">
    <script src="/js/analytics.js"></script>
</head>
<body>
    <header>
        <nav>
            <a href="/">Home</a>
            <a href="/products">Products</a>
            <a href="/about">About</a>
        </nav>
    </header>

    <main>
        <section class="hero">
            <h1>About Terna Systems</h1>
            <p>We are a leading provider of machine control and positioning technology
               for the construction industry.</p>
        </section>

        <section class="team">
            <h2>Our Team</h2>
            <p>Founded in 2015, our team of 50 engineers works from Gothenburg, Sweden.</p>
        </section>

        <section class="values">
            <h2>Our Values</h2>
            <ul>
                <li>Innovation in positioning</li>
                <li>Customer-first approach</li>
                <li>Sustainable technology</li>
            </ul>
        </section>
    </main>

    <aside class="sidebar">
        <h3>Latest News</h3>
        <p>Check our blog for updates.</p>
    </aside>

    <footer>
        <p>&copy; 2025 Terna Systems AB. All rights reserved.</p>
        <nav><a href="/privacy">Privacy</a></nav>
    </footer>

    <div class="cookie-consent">
        <p>We use cookies. <button>Accept</button></p>
    </div>

    <script>
        document.querySelector('.cookie-consent').style.display = 'block';
    </script>
</body>
</html>"""

    def test_extracts_main_content(self):
        text = _strip_html(self.REALISTIC_PAGE)
        assert "About Terna Systems" in text
        assert "machine control" in text
        assert "50 engineers" in text
        assert "Innovation in positioning" in text

    def test_removes_navigation(self):
        text = _strip_html(self.REALISTIC_PAGE)
        assert "Products" not in text

    def test_removes_footer(self):
        text = _strip_html(self.REALISTIC_PAGE)
        assert "All rights reserved" not in text
        assert "Privacy" not in text

    def test_removes_scripts(self):
        text = _strip_html(self.REALISTIC_PAGE)
        assert "analytics" not in text
        assert "document.querySelector" not in text
        assert "cookie-consent" not in text

    def test_removes_sidebar_when_main_exists(self):
        text = _strip_html(self.REALISTIC_PAGE)
        # <main> narrows scope, so sidebar content should be excluded
        assert "Latest News" not in text

    def test_extracts_title(self):
        assert _extract_html_title(self.REALISTIC_PAGE) == "Terna Systems - About Us"

    def test_extracts_meta(self):
        meta = _extract_meta_descriptions(self.REALISTIC_PAGE)
        assert "machine control solutions" in meta
        assert "positioning technology" in meta

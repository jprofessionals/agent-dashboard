from html.parser import HTMLParser
from importlib import resources
from pathlib import Path
import subprocess
import sys
import unittest

from agent_dashboard.documents import render


class Elements(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.elements = []
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    def attrs(self, tag):
        return [attrs for name, attrs in self.elements if name == tag]


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.dashboard = "/d/project/owner/"
        self.base = self.dashboard + "artifacts/design/" + "a" * 64 + "/"
        self.manifest = {
            "schema": 1, "name": "design", "title": "Mobile design",
            "status": "Conceptual", "backTo": self.dashboard + "#card-design",
            "document": "design.md", "images": ["mobile.png", "desktop.jpg"],
            "files": {}, "revision": "a" * 64,
        }

    def page(self, source):
        return render(self.manifest, source, self.base, self.dashboard).decode("utf-8")

    def test_navigation_status_revision_and_utf8_title(self):
        self.manifest["title"] = "Mobil æ <script>"
        page = self.page("# Design")
        self.assertIn("Mobil æ &lt;script&gt;", page)
        self.assertIn("Design status: <strong>Conceptual</strong>", page)
        self.assertIn("a" * 64, page)
        self.assertIn('href="' + self.dashboard + '#card-design"', page)
        self.assertIn('href="' + self.dashboard + '">Dashboard</a>', page)
        self.assertIn('content="width=device-width, initial-scale=1"', page)

    def test_feedback_returns_to_authoritative_card_composer(self):
        links = Elements(self.page("# Design")).attrs("a")
        self.assertIn({"href": self.dashboard + "?feedback=design#card-design"}, links)
        self.manifest["backTo"] = "javascript:alert(1)"
        self.assertNotIn("?feedback=", self.page(""))

    def test_missing_and_unsafe_back_links_fall_back_to_dashboard(self):
        for back in ("", "javascript:alert(1)", "https://other.example/", "//other.example/", "/outside/"):
            with self.subTest(back=back):
                self.manifest["backTo"] = back
                self.assertIn('href="' + self.dashboard + '">Back to approval</a>', self.page(""))

    def test_approval_links_accept_registered_ids_with_dots_and_underscores(self):
        back = "/d/project_v2.preview/design_owner.main/#card-review_1.2"
        self.manifest["backTo"] = back
        self.assertIn('href="' + back + '">Back to approval</a>', self.page(""))

    def test_markdown_core_formatting_and_literal_wireframe(self):
        page = self.page("""# Heading

Paragraph with **bold**, *emphasis*, `inline <code>` and [Docs](https://example.com/docs).

- First
- Second

1. One
2. Two

```text
+---------+
| <phone> |
+---------+
```

| Screen | Purpose |
| :--- | ---: |
| Home | **Start** |
""")
        for fragment in ("<h1>Heading</h1>", "<strong>bold</strong>", "<em>emphasis</em>",
                         "<code>inline &lt;code&gt;</code>", '<a href="https://example.com/docs">Docs</a>',
                         "<ul><li>First</li><li>Second</li></ul>", "<ol><li>One</li><li>Two</li></ol>",
                         "<pre><code>+---------+\n| &lt;phone&gt; |\n+---------+</code></pre>",
                         '<th scope="col">Screen</th>', "<td><strong>Start</strong></td>"):
            self.assertIn(fragment, page)

    def test_unclosed_fence_is_literal_and_headings_interrupt_paragraphs(self):
        page = self.page("Intro\n## Next\n~~~\n<img src=x onerror=alert(1)>\n")
        self.assertIn("<p>Intro</p>\n<h2>Next</h2>", page)
        self.assertIn("<pre><code>&lt;img src=x onerror=alert(1)&gt;</code></pre>", page)

    def test_long_hostile_inline_delimiters_complete_within_bounded_timeout(self):
        # A subprocess timeout prevents a parser regression from hanging the suite.
        script = '''
from agent_dashboard.documents import _inline
size = 512 * 1024
for source in ("x" + "`" * size, "[" * size,
               "![" * (size // 2), "[" * (size // 2) + "](" + "a" * (size // 2),
               "*_" * (size // 2)):
    result = _inline(source)
    assert result
assert _inline("before ``unsupported`` after") == "before ``unsupported`` after"
'''
        result = subprocess.run([sys.executable, "-c", script], capture_output=True,
                                text=True, timeout=8, cwd=Path(__file__).parents[1])
        self.assertEqual(0, result.returncode, result.stderr)

    def test_html_and_metadata_cannot_inject_elements_or_attributes(self):
        self.manifest["title"] = '</title><script src="evil"></script>'
        self.manifest["status"] = '<img src=x onerror="evil()">'
        page = self.page('<script>alert(1)</script>\n<svg onload="evil()"></svg>\n<iframe src="https://evil"></iframe>')
        elements = Elements(page)
        for tag in ("script", "svg", "iframe", "object", "embed"):
            self.assertEqual([], elements.attrs(tag))
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        for _, attrs in elements.elements:
            self.assertFalse(any(key.startswith("on") for key in attrs))

    def test_active_links_and_external_images_never_become_requests(self):
        source = "\n\n".join("[bad](" + url + ")" for url in (
            "javascript:alert", "JaVaScRiPt:alert", "java%73cript:alert", "data:text/html,evil",
            "file:///etc/passwd", "vbscript:evil", "//evil.example/x", "%2f%2fevil.example/x",
            "https:%5c%5cevil.example", "https://evil.example/%0aevil",
        ))
        source += '\n\n![Remote](https://evil.example/image.png)\n\n![Inline](mobile.png)'
        elements = Elements(self.page(source))
        self.assertEqual([self.manifest["backTo"], self.dashboard,
                          self.dashboard + "?feedback=design#card-design"],
                         [a["href"] for a in elements.attrs("a")])
        self.assertEqual([self.base + "files/mobile.png", self.base + "files/desktop.jpg"],
                         [a["src"] for a in elements.attrs("img")])

    def test_safe_links_and_quoted_attributes(self):
        page = self.page('[Root](/d/project/owner/) [Anchor](#review) [Relative](details) '
                         '[Web](https://example.com/?q="quoted"&x=1)')
        hrefs = [a["href"] for a in Elements(page).attrs("a")]
        for url in (self.dashboard, "#review", "details", 'https://example.com/?q="quoted"&x=1'):
            self.assertIn(url, hrefs)
        self.assertIn("&quot;quoted&quot;&amp;x=1", page)

    def test_images_stay_in_manifest_order_and_css_supports_mobile(self):
        page = self.page("![mobile](mobile.png) ![mobile again](mobile.png)")
        images = Elements(page).attrs("img")
        self.assertEqual(2, len(images))
        self.assertEqual(["mobile.png", "desktop.jpg"], [image["alt"] for image in images])
        self.assertIn("<figcaption>mobile.png</figcaption>", page)
        css = resources.files("agent_dashboard.web").joinpath("artifacts.css").read_text()
        for rule in ("max-width:100%", "height:auto", "overflow-x:auto", "flex-direction:column", "@media(max-width:480px)"):
            self.assertIn(rule, css)


if __name__ == "__main__":
    unittest.main()

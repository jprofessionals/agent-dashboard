"""Small, escaped Markdown renderer for explicitly published design documents.

This is a deliberately limited Markdown subset, not a CommonMark parser. Images
are shown once in the publication's image section; Markdown image references
become alt text and never cause a remote fetch.
Inline code supports single backticks; longer inline backtick runs stay literal.
"""

from html import escape
import re
from urllib.parse import quote, unquote, urlsplit


def _safe_url(value):
    """Allow HTTP(S) and ordinary same-origin references, never active schemes."""
    decoded = unquote(value)
    if not value or any(ord(c) <= 32 or ord(c) == 127 for c in decoded):
        return False
    if "\\" in decoded or decoded.startswith("//"):
        return False
    try:
        parsed = urlsplit(decoded)
        if parsed.scheme:
            return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)
        return not parsed.netloc and ":" not in decoded.split("/", 1)[0]
    except ValueError:
        return False


def _inline(source):
    """Scan forward, caching failed delimiter searches to bound hostile input."""
    parts = []
    literal = []
    failed = set()
    i = 0

    def emit(fragment):
        if literal:
            parts.append(escape("".join(literal)))
            literal.clear()
        parts.append(fragment)

    while i < len(source):
        char = source[i]
        if char == "`":
            run_end = i + 1
            while run_end < len(source) and source[run_end] == "`":
                run_end += 1
            if run_end > i + 1:
                literal.append(source[i:run_end])
                i = run_end
                continue
        image = source.startswith("![", i)
        if (char == "[" or image) and "link" not in failed:
            label_start = i + (2 if image else 1)
            close = source.find("](", label_start)
            end = source.find(")", close + 2) if close >= 0 else -1
            if end < 0:
                failed.add("link")
            else:
                label = source[label_start:close]
                url = source[close + 2:end]
                if "\n" in label or any(c.isspace() for c in url):
                    literal.append(source[i:end + 1])
                elif not image and _safe_url(url):
                    emit('<a href="' + escape(url, quote=True) + '">' + escape(label) + "</a>")
                else:
                    emit(escape(label))
                i = end + 1
                continue
        if char in "`*_":
            delimiter = char * (2 if char != "`" and source.startswith(char * 2, i) else 1)
            if delimiter not in failed:
                start = i + len(delimiter)
                end = source.find(delimiter, start)
                if end < 0:
                    failed.add(delimiter)
                else:
                    content = source[start:end]
                    if content and "\n" not in content:
                        tag = "code" if char == "`" else "strong" if len(delimiter) == 2 else "em"
                        emit("<" + tag + ">" + escape(content) + "</" + tag + ">")
                    else:
                        literal.append(source[i:end + len(delimiter)])
                    i = end + len(delimiter)
                    continue
        literal.append(char)
        i += 1
    if literal:
        parts.append(escape("".join(literal)))
    return "".join(parts)


_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*)$")
_LIST = re.compile(r"^\s*([-+*]|\d+[.)])\s+(.*)$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def _cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _table_separator(line):
    cells = _cells(line)
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells)


def _markdown(source):
    lines = source.splitlines()
    result = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        fence = _FENCE.match(line)
        heading = _HEADING.match(line)
        item = _LIST.match(line)
        if fence:
            marker = fence.group(1)
            code = []
            i += 1
            while i < len(lines):
                if re.fullmatch(r" {0,3}" + re.escape(marker[0]) + "{" + str(len(marker)) + r",}\s*", lines[i]):
                    i += 1
                    break
                code.append(lines[i])
                i += 1
            result.append("<pre><code>" + escape("\n".join(code)) + "</code></pre>")
            continue
        if heading:
            level = str(len(heading.group(1)))
            result.append("<h" + level + ">" + _inline(heading.group(2)) + "</h" + level + ">")
            i += 1
            continue
        if i + 1 < len(lines) and "|" in line and _table_separator(lines[i + 1]):
            headers = _cells(line)
            rows = []
            i += 2
            while i < len(lines) and lines[i].strip() and "|" in lines[i]:
                cells = _cells(lines[i])[:len(headers)]
                cells += [""] * (len(headers) - len(cells))
                rows.append("<tr>" + "".join("<td>" + _inline(c) + "</td>" for c in cells) + "</tr>")
                i += 1
            result.append('<div class="document-table"><table><thead><tr>' +
                          "".join('<th scope="col">' + _inline(c) + "</th>" for c in headers) +
                          "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>")
            continue
        if item:
            ordered = item.group(1)[0].isdigit()
            tag = "ol" if ordered else "ul"
            items = []
            while i < len(lines):
                item = _LIST.match(lines[i])
                if not item or item.group(1)[0].isdigit() != ordered:
                    break
                items.append("<li>" + _inline(item.group(2)) + "</li>")
                i += 1
            result.append("<" + tag + ">" + "".join(items) + "</" + tag + ">")
            continue
        paragraph = [line]
        i += 1
        while i < len(lines) and lines[i].strip():
            if _HEADING.match(lines[i]) or _LIST.match(lines[i]) or _FENCE.match(lines[i]):
                break
            if i + 1 < len(lines) and "|" in lines[i] and _table_separator(lines[i + 1]):
                break
            paragraph.append(lines[i])
            i += 1
        result.append("<p>" + _inline("\n".join(paragraph)) + "</p>")
    return "\n".join(result)


def render(manifest, markdown, base_url, dashboard_url):
    """Render a validated, immutable publication as UTF-8 HTML bytes."""
    title = escape(manifest["title"])
    back = manifest.get("backTo") or dashboard_url
    # Navigation remains same-origin even if render is called without validation.
    if not re.fullmatch(
        r"/d/[a-z0-9][a-z0-9._-]{0,39}/[a-z0-9][a-z0-9._-]{0,39}/(?:#card-[A-Za-z0-9._-]{1,40})?",
        back,
    ):
        back = dashboard_url
    feedback = ""
    if "#card-" in back:
        destination, card = back.split("#card-", 1)
        feedback = ('<a href="' + escape(destination + "?feedback=" + quote(card, safe="") +
                    "#card-" + card, quote=True) + '">Give feedback on this design</a>')
    images = []
    for filename in manifest["images"]:
        caption = escape(filename)
        src = escape(base_url + "files/" + quote(filename, safe=""), quote=True)
        images.append('<figure><img src="' + src + '" alt="' + caption +
                      '" loading="lazy"><figcaption>' + caption + '</figcaption></figure>')
    image_section = ""
    if images:
        image_section = ('<section class="document-images" aria-label="Design images">'
                         '<h2>Design images</h2>' +
                         "".join(images) + "</section>")
    page = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>' + title + '</title><link rel="stylesheet" href="/static/app.css">'
            '<link rel="stylesheet" href="/static/artifacts.css"></head>'
            '<body class="design-document"><main><nav aria-label="Document navigation">'
            '<a href="' + escape(back, quote=True) + '">Back to approval</a>'
            '<a href="' + escape(dashboard_url, quote=True) + '">Dashboard</a>' + feedback + '</nav>'
            '<header class="document-header"><h1>' + title + '</h1>'
            '<p class="document-status">Design status: <strong>' + escape(manifest["status"]) +
            '</strong></p><p class="document-revision">Immutable revision: <code>' +
            escape(manifest["revision"]) + '</code></p></header>'
            '<article class="document-markdown">' + _markdown(markdown) + '</article>' +
            image_section + '</main></body></html>')
    return page.encode("utf-8")

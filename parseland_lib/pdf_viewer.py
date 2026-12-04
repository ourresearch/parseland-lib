"""A stored page that is a PDF.js viewer showing the work's PDF (arXiv's /pdf/ links, "epdf" readers): the viewer's
text layer is the only text the page has. Each rendered line is a run of absolutely placed <span>s; the abstract is
the text after the first page's "Abstract" heading, up to the next section heading or keyword line."""
import re

_TOP = re.compile(r"top:\s*(?:(\d+(?:\.\d+)?|\.\d+)%|calc\(var\(--scale-factor\)\s*\*\s*(\d+(?:\.\d+)?|\.\d+)px\))")
_SIZE = re.compile(r"font-size:\s*calc\(var\(--scale-factor\)\s*\*\s*(\d+(?:\.\d+)?|\.\d+)px\)")
_PAGE_HEIGHT = re.compile(r"height:\s*(?:round\()?\s*var\(--scale-factor\)\s*\*\s*(\d+(?:\.\d+)?|\.\d+)px")

_HEADING = re.compile(r"^\s*(?:abstract|a\s?b\s?s\s?t\s?r\s?a\s?c\s?t|summary)\b\s*[.:—–-]?\s*(.*)$", re.I | re.S)
_STOP = re.compile(
    r"^\s*(?:(?:\d+|[IVX]+)\s*\.?\s*)?(?:introduction|background|motivation)\b"
    r"|^\s*(?:key\s*-?words?|index\s+terms|subject\s+(?:areas|classification)|mathematics\s+subject|msc|pacs|ams\b|"
    r"ccs\s+concepts|jel\b|contents\b|received\b|accepted\b|published\b|preprint\s+submitted|"
    r"\*?\s*corresponding\s+author)", re.I)
_SECTION_NUMBER = re.compile(r"^\s*(?:\d+|[IVX]+)\s*\.?\s+[A-Z]")


def _lines(layer):
    """The layer's text lines in reading (DOM) order: [(top px, main font size, text)]."""
    height_match = _PAGE_HEIGHT.search(layer.get("style") or "")
    height = float(height_match.group(1)) if height_match else 792.0
    lines = []
    for span in layer.find_all("span"):
        if span.find("span") is not None:
            continue
        style = span.get("style") or ""
        top_match = _TOP.search(style)
        if not top_match:
            continue
        top = float(top_match.group(1)) * height / 100 if top_match.group(1) else float(top_match.group(2))
        size_match = _SIZE.search(style)
        size = float(size_match.group(1)) if size_match else 10.0
        text = span.get_text()
        if lines:
            line = lines[-1]
            line_size = line[1] or size
            if -1.5 * line_size <= top - line[0] <= 0.7 * line_size:
                line[2].append(text)
                if text.strip() and size > line[1]:
                    line[1] = size
                continue
        lines.append([top, size if text.strip() else 0.0, [text]])
    return [(top, size, " ".join("".join(parts).split())) for top, size, parts in lines]


def _join(lines):
    out = ""
    for text in lines:
        if not out:
            out = text
        elif out.endswith("-") and text[:1].islower() and len(out) > 1 and out[-2].isalpha():
            out = out[:-1] + text
        else:
            out += " " + text
    return out


def pdf_viewer_abstract(soup):
    """The abstract printed under the "Abstract" heading of the viewer's first two rendered pages, or None."""
    for layer in soup.select("div.textLayer")[:2]:
        lines = [line for line in _lines(layer) if line[2]]
        for i, (top, size, text) in enumerate(lines):
            match = _HEADING.match(text)
            if not match or (not match.group(1) and len(text) > 12):
                continue
            first = match.group(1).strip()
            body, body_size, last_top = ([first] if first else []), (size if first else None), top
            for next_top, next_size, next_text in lines[i + 1:]:
                if body_size is None:
                    body_size = next_size
                gap = next_top - last_top
                allowed = (2.6 if body else 4.5) * max(body_size, 0 if body else size)
                if _STOP.match(next_text) or gap > allowed or gap < -3 * body_size:
                    break
                if body and _SECTION_NUMBER.match(next_text) and next_size > 1.05 * body_size:
                    break
                body.append(next_text)
                last_top = next_top
            abstract = _join(body)
            if len(abstract) >= 200:
                return abstract
            return None
    return None


# --- the byline: names under the title, their affiliation marks, the affiliations and notes below them ------------

_MARK_SYMBOLS = "*∗†‡§¶#"
_MARK_TOKEN = re.compile(r"\d{1,2}[a-z]?|[*∗†‡§¶#]")
_JUNK_LINE = re.compile(r"^\s*(?:arXiv:|published\s+as|preprint|research\s+article|date\s+of\s+publication|"
                        r"digital\s+object|version\b|accepted\b|received\b|journal\s+of\b|vol\.|volume\b|doi\b)", re.I)
_AFF_STOP = re.compile(
    r"@|^\s*\(?dated\b|^\s*(?:abstract|a\s?b\s?s\s?t\s?r\s?a\s?c\s?t|summary)\b|corresponding\s+author|supporting\s+"
    r"information|^\s*(?:version|received|accepted|published|submitted|keywords?|key\s+words|e-?mail)\b|"
    r"\b(?:january|february|march|april|may|june|july|august|september|october|november|december)\s+\d{4}\b|"
    r"^\s*\d{1,2}\s+(?:january|february|march|april|may|june|july|august|september|october|november|december)\b",
    re.I)
_NAME_WORD = re.compile(r"^(?:[A-ZÀ-ÖØ-Þ][^\s\d,;()]*|[A-Z]\.|(?:van|von|der|den|de|da|di|del|della|dos|du|la|le|y|bin|"
                        r"ibn|al|el|ter|ten|zu)|[a-z]{1,3}-[A-Z][^\s\d,;()]*)$")
_AFF_SPLIT = re.compile(r"⟨\s*(\d{1,2}[a-z]?)\s*⟩|(?:^|(?<=[\s,;（(]))(\d{1,2}[a-z]?)\.?\s*(?=[A-ZÀ-Þ])")
_NOT_NAME = re.compile(r"\b(?:universit|department|institut|laborator|college|school|faculty|cent(?:er|re)|academy|"
                       r"hospital|research|inc|ltd|gmbh|corporation|company|ministry|abstract|introduction|"
                       r"dissertation|thesis|journal|conference|proceedings|article|paper|volume|press|information|supporting|"
                       r"supplementa|materials?\b|letter|review|communication|report|edition|chapter|section|notes?\b)", re.I)


_TITLE_WORDS = {"with", "on", "of", "for", "the", "and", "in", "to", "a", "an", "from", "via", "using", "by", "towards",
                "toward", "into", "at", "is", "are", "its", "their", "new", "study", "analysis", "approach", "model"}


def _segment_lines(layer):
    """The layer's lines as [(top, size, [(text, size)])], in DOM order (as _lines, keeping each span's size)."""
    height_match = _PAGE_HEIGHT.search(layer.get("style") or "")
    height = float(height_match.group(1)) if height_match else 792.0
    lines = []
    for span in layer.find_all("span"):
        if span.find("span") is not None:
            continue
        style = span.get("style") or ""
        top_match = _TOP.search(style)
        if not top_match:
            continue
        top = float(top_match.group(1)) * height / 100 if top_match.group(1) else float(top_match.group(2))
        size_match = _SIZE.search(style)
        size = float(size_match.group(1)) if size_match else 10.0
        text = span.get_text()
        if lines:
            line = lines[-1]
            line_size = line[1] or size
            if -1.5 * line_size <= top - line[0] <= 0.7 * line_size:
                line[2].append((text, size))
                if text.strip() and size > line[1]:
                    line[1] = size
                continue
        lines.append([top, size if text.strip() else 0.0, [(text, size)]])
    return [line for line in lines if "".join(t for t, _ in line[2]).strip()]


def _marked_text(line):
    """The line's text with its superscript spans (smaller than the line's type) wrapped as ⟨marks⟩."""
    out = []
    for text, size in line[2]:
        if text.strip() and size < 0.85 * line[1]:
            out.append("⟨" + text.strip() + "⟩")
        else:
            out.append(text)
    return " ".join("".join(out).split())


def _plain(line):
    return " ".join("".join(t for t, _ in line[2]).split())


def _marks(text):
    return _MARK_TOKEN.findall(text)


def _valid_name(name):
    words = name.split()
    if not 2 <= len(words) <= 6 or _NOT_NAME.search(name) or not words[0][:1].isupper() or any(
            w.lower().rstrip(":") in _TITLE_WORDS or w.endswith(":") for w in words):
        return False
    return all(_NAME_WORD.match(w) for w in words)


def _parse_byline(text):
    """[(name, [marks])] from a byline's marked text, or None when any part of it is not a name."""
    text = re.sub(r"\((?:[^()⟨⟩]*)\)", " ", text)  # "(Fellow, IEEE)"
    authors = []
    for piece in re.split(r"(⟨[^⟩]*⟩|,|;|\band\b|&)", text):
        if not piece or not piece.strip() or piece.strip() in (",", ";", "and", "&"):
            continue
        piece = piece.strip()
        if piece.startswith("⟨"):
            if not authors:
                return None
            authors[-1][1].extend(_marks(piece))
            continue
        lead = re.match(r"^[\d\s*∗†‡§¶#]+(?:[a-z](?=\s|$))?", piece)
        if lead and lead.group(0).strip():
            if not authors:
                return None
            authors[-1][1].extend(_marks(lead.group(0)))
            piece = piece[lead.end():].strip()
        trail = re.search(r"(?:\d[a-z]?|[\s*∗†‡§¶#])+$", piece)  # one digit a step: \d{1,2} here backtracks exponentially on a digit run
        marks = []
        if trail and trail.group(0).strip():
            marks = _marks(trail.group(0))
            piece = piece[:trail.start()].strip()
        if not piece:
            if not authors:
                return None
            authors[-1][1].extend(marks)
            continue
        if not _valid_name(piece):
            return None
        authors.append((piece, marks))
    if len(authors) == 1 and not authors[0][1] and authors[0][0].isupper():
        return None  # a lone unmarked capitalised line is a title's last line ("DATA COMPRESSION"), not a byline
    return authors or None


def _clean_aff(text):
    text = re.sub(r"\s*\([^()]*mail[^()]*\)", "", text, flags=re.I)
    text = re.sub(r"\s*(?:e-?mail|email)\s*:.*$", "", text, flags=re.I)
    return " ".join(text.strip(" ,;（）()").split()) or None


def pdf_viewer_authors(soup):
    """[{name, affiliations, is_corresponding}] from the byline of the viewer's first rendered page, or []."""
    layers = soup.select("div.textLayer")
    if not layers:
        return []
    lines = _segment_lines(layers[0])
    lines = [line for line in lines if not _JUNK_LINE.match(_plain(line))]
    head = []
    for line in lines:
        if _HEADING.match(_plain(line)) and len(_plain(line)) < 40 or len(head) >= 30:
            break
        head.append(line)
    if not head:
        return []
    top_size = max(line[1] for line in head)
    title_end = next(i for i, line in enumerate(head) if line[1] >= top_size - 0.3)
    while title_end < len(head) and head[title_end][1] >= top_size - 0.3:
        title_end += 1
    byline = None
    for start in [title_end, title_end + 1, title_end + 2] + list(range(min(6, title_end))):
        if start >= len(head):
            continue
        size = head[start][1]
        end = start + 1  # the block: lines of the byline's type, each run on from a line that lists or marks names
        while end < len(head) and abs(head[end][1] - size) <= 0.1 * size and not _AFF_STOP.search(
                _plain(head[end])) and re.search(r"[,;&⟩]|\band\b", _marked_text(head[end - 1])):
            end += 1
        for stop in range(end, start, -1):
            if byline := _parse_byline(" ".join(_marked_text(line) for line in head[start:stop])):
                end = stop
                break
        if byline:
            break
    if not byline:
        return []
    if len(byline) == 1 and not byline[0][1] and (grid := _grid_byline(head, start)):
        return grid
    notes, aff_lines = [], []
    for line in head[end:]:
        plain = _plain(line)
        if plain[:1] in _MARK_SYMBOLS:
            notes.append(plain)
            continue
        if _AFF_STOP.search(plain) or len(aff_lines) >= 20:
            break
        aff_lines.append(line)
    tail = [_plain(line) for line in lines[len(head):]]
    numbered = any(m[0].isdigit() for _, marks in byline for m in marks)
    affs_by_mark = {}
    if numbered:
        text = " ".join(_marked_text(line) for line in aff_lines)
        parts = _AFF_SPLIT.split(text)
        for i in range(1, len(parts) - 2, 3):
            mark = parts[i] or parts[i + 1]
            aff = _clean_aff(re.sub(r"⟨[^⟩]*⟩", "", parts[i + 2]))
            if aff and mark not in affs_by_mark:
                affs_by_mark[mark] = aff
    shared = _clean_aff(" ".join(_plain(line) for line in aff_lines)) if not numbered and len(aff_lines) <= 6 else None
    # footnotes keyed by symbol marks: "∗Corresponding author", "†These authors contributed equally", or an affiliation
    symbol_notes = {}
    for note in notes + [t for t in tail if t[:1] in _MARK_SYMBOLS]:
        symbol_notes.setdefault(note[0], note[1:].strip())
    corresponding_names = [m.group(1) for t in [_plain(line) for line in head] + tail
                           if (m := re.match(r"^\s*corresponding\s+author\s*:\s*([^(@,;]+)", t, re.I))]
    authors = []
    for name, marks in byline:
        affiliations, corresponding = [], False
        for mark in marks:
            if mark[0].isdigit():
                keys = [mark] if mark in affs_by_mark else (
                    list(mark) if mark.isdigit() and all(d in affs_by_mark for d in mark) else [])
                affiliations.extend(affs_by_mark[k] for k in keys if affs_by_mark[k] not in affiliations)
                continue
            note = symbol_notes.get(mark)
            if note is None:
                corresponding = corresponding or mark in "*∗"
            elif re.search(r"orrespond", note):
                corresponding = True
            elif not re.search(r"contribut|equal|^e-?mail", note, re.I) and (aff := _clean_aff(note.rstrip("."))):
                if _NOT_NAME.search(aff) and aff not in affiliations:
                    affiliations.append(aff)
        if shared and not affiliations:
            affiliations = [shared]
        if any(_same_name(name, other) for other in corresponding_names):
            corresponding = True
        authors.append({"name": name, "affiliations": affiliations, "is_corresponding": corresponding or None})
    return authors


def _grid_byline(head, start):
    """Authors printed side by side, each over their own affiliation lines and e-mail (NeurIPS-style): [authors] when
    at least two such blocks follow one another, else None."""
    authors, i = [], start
    while i < len(head):
        parsed = _parse_byline(_marked_text(head[i]))
        if not parsed or len(parsed) != 1 or parsed[0][1]:
            break
        j = i + 1
        while j < len(head) and j - i <= 6 and "@" not in _plain(head[j]):
            j += 1
        if j >= len(head) or "@" not in _plain(head[j]):
            break
        aff = _clean_aff(", ".join(_plain(line) for line in head[i + 1:j]))
        authors.append({"name": parsed[0][0], "affiliations": [aff] if aff else [], "is_corresponding": None})
        i = j + 1
    return authors if len(authors) >= 2 else None


def _same_name(a, b):
    fold = lambda s: re.sub(r"[^a-z]", "", s.lower())
    return fold(a) == fold(b)

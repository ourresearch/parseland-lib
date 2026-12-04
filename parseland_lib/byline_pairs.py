"""(author name, [affiliation, ...]) pairs from byline pop-ups and affiliation blocks the publisher parsers don't read.

Used through parse._fill_affiliations_by_name: only when the winning parser gave no author an affiliation, and only for
the parsed author whose name matches.
"""
import copy
import re

from bs4 import NavigableString, Tag

from parseland_lib.publisher.parsers.utils import squash

_EMAIL_TAIL = re.compile(r"[,;]?\s*(e-?mail|email address)\s*:.*$", re.I | re.S)


def _entries(container):
    """The container's text split at <br/>, up to PubFactory's "Search for other papers by" links; <sup> labels
    dropped."""
    entries, current = [], []
    for node in container.children:
        if isinstance(node, Tag) and node.name == "br":
            entries.append("".join(current))
            current = []
            continue
        if isinstance(node, Tag) and node.name in ("sup", "a", "script", "style"):
            continue
        text = str(node) if isinstance(node, NavigableString) else node.get_text(" ")
        if "Search for other papers" in text:
            break
        current.append(text)
    entries.append("".join(current))
    out = []
    for entry in entries:
        entry = squash(_EMAIL_TAIL.sub("", squash(entry))).strip(" ,;")
        if "Search for other papers" in entry:
            break
        if len(entry) > 2:
            out.append(entry)
    return out


def _surname(name):
    words = [w for w in name.split() if not re.fullmatch(r"(jr|sr|ii|iii|iv)\.?", w, re.I)]
    return words[-1].lower() if words else ""


def _grouped_note(text):
    """[(institution, {surname, ...})] from an affiliation note that names each institution's authors in brackets:
    "From the Department of X, City (Hayes and Hegsted), and the Institute of Y (Rousseau)." [] for any other text."""
    if not re.match(r"from\s+the\b", text, re.I):
        return []
    out, start = [], 0
    for m in re.finditer(r"\(([^()]+)\)", text):
        aff = re.sub(r"^\s*[,;]?\s*(and\s+)?(from\s+)?(the\s+)?", "", text[start:m.start()], flags=re.I).strip(" ,;")
        names = {n.strip().lower() for n in re.split(r",|\band\b", m.group(1)) if n.strip()}
        if not aff or not names or any(len(n.split()) > 2 for n in names):
            return []
        out.append((aff, names))
        start = m.end()
    if not out or len(text[start:].strip(" .;,")) > 0:
        return []
    return out


def pubfactory_pairs(soup):
    """PubFactory (Brill, AMS, Human Kinetics, AVMA, ASTMH ...): each byline name's pop-up prints the author's
    affiliations, one per line, before its "Search for other papers by" links. An affiliation note naming several
    authors' institutions ("From the ... (Orning, Ross); and the ...") is not one author's: skipped."""
    out = []
    for pop in soup.select(".contributor-details-pop-up"):
        name_tag = pop.select_one(".contributor-details-pop-up-name")
        aff_tag = pop.select_one(".contributor-details-pop-up-affiliation")
        if name_tag is None or aff_tag is None:
            continue
        name = squash(name_tag.get_text(" "))
        if aff_tag.find("affiliation") is not None:
            affs = [squash(a.get_text(" ")) for a in aff_tag.find_all("affiliation")]
        else:
            affs = _entries(aff_tag)
        if len(affs) == 1 and (grouped := _grouped_note(affs[0])):
            affs = [aff for aff, surnames in grouped if _surname(name) in surnames]
        elif any(re.match(r"(from|and)\s+the\b", a, re.I) or ";" in a for a in affs):
            continue
        if name and affs:
            out.append((name, list(dict.fromkeys(affs))))
    return out


def muse_pairs(soup):
    """Project MUSE prints the author's affiliation after the text: div.aff-block > div.aff-entry with div.aff-name
    and div.aff-text."""
    out = []
    for entry in soup.select("div.aff-block div.aff-entry"):
        name, text = entry.select_one(".aff-name"), entry.select_one(".aff-text")
        if name is not None and text is not None:
            name, text = squash(name.get_text(" ")), squash(text.get_text(" "))
            if name and text:
                out.append((name, [text]))
    return out


def iated_pairs(soup):
    """IATED Digital Library: div#autores names (a.library_result_author) with <sup> numbers, div#instituciones lines
    ("<sup>1</sup> University ...<br/>"); a single unnumbered line is every author's."""
    box, insts = soup.find(id="autores"), soup.find(id="instituciones")
    if box is None or insts is None:
        return []
    lines, current, label = {}, [], None
    unnumbered = []
    for node in list(insts.children) + [None]:
        if node is None or (isinstance(node, Tag) and node.name == "br"):
            text = squash("".join(current))
            if text:
                if label is None:
                    unnumbered.append(text)
                else:
                    lines[label] = text
            current, label = [], None
        elif isinstance(node, Tag) and node.name == "sup":
            label = squash(node.get_text())
        else:
            current.append(str(node) if isinstance(node, NavigableString) else node.get_text(" "))
    out = []
    for entry in box.select("div.d-inline-block"):
        name = entry.select_one("a.library_result_author")
        if name is None:
            continue
        sup = entry.find("sup")
        if sup is not None:
            affs = [lines.get(n.strip()) for n in sup.get_text().split(",")]
            affs = [a for a in affs if a]
        else:
            affs = unnumbered if len(unnumbered) == 1 and not lines else []
        if affs:
            out.append((squash(name.get_text(" ")), affs))
    return out


def anchor_pairs(soup):
    """Atypon's byline (a.author-name) followed by links to the affiliation list's anchors (<a href="#af1-...">
    <sup>1</sup></a>), the list printed elsewhere as <li><a name="af1-..."></a><sup>1</sup>Department ...</li>."""
    out = []
    links = soup.select("a.author-name")
    # the anchors indexed once (a soup.find per mark rescans the page: quadratic on a long byline)
    named, ids = {}, {}
    if links:
        for tag in soup.find_all(True):
            if tag.name == "a" and tag.get("name"):
                named.setdefault(tag["name"], tag)
            if tag.get("id"):
                ids.setdefault(tag["id"], tag)
    for link in links:
        name = squash(link.get("title") or link.get_text(" "))
        affs = []
        for sibling in link.find_next_siblings():
            if "author-name" in (sibling.get("class") or []):
                break
            href = sibling.get("href") or "" if sibling.name == "a" else ""
            if not href.startswith("#") or len(href) < 2:
                continue
            target = named.get(href[1:]) or ids.get(href[1:])
            item = target.find_parent("li") if target is not None else None
            if item is None or item.find_parent(class_=re.compile(r"affiliation")) is None:
                continue
            item = copy.copy(item)
            for sup in item.find_all("sup"):
                sup.decompose()
            text = squash(item.get_text(" "))
            if text and text not in affs:
                affs.append(text)
        if name and affs:
            out.append((name, affs))
    return out

_SUP_NUM = re.compile(r"^\s*(\d{1,2})\s*$")


def _br_lines(container):
    """The container's <br>-separated lines, each a list of (text, is_sup) pieces."""
    lines, cur = [], []
    for node in container.descendants:
        if isinstance(node, Tag) and node.name == "br":
            lines.append(cur)
            cur = []
        elif isinstance(node, NavigableString):
            if node.parent.name in ("script", "style"):
                continue
            sup = node.find_parent("sup") is not None
            if str(node).strip():
                cur.append((str(node), sup))
            elif cur:
                cur.append((" ", False))
    lines.append(cur)
    return [l for l in lines if any(t.strip() for t, _ in l)]


def _marked_byline(pieces):
    """[(name, marks)] from a byline line: names in plain text, each followed by its <sup> marks."""
    out, name, marks = [], "", []
    for text, sup in pieces:
        if sup:
            marks.append(text)
            continue
        if marks:
            out.append((name, "".join(marks)))
            name, marks = "", []
        name += text
    if marks:
        out.append((name, "".join(marks)))
    elif name.strip(" ,;"):
        return []  # a name with no mark: not this shape
    result = []
    for name, mark in out:
        name = re.sub(r"\s+", " ", name).strip(" ,;")
        name = re.sub(r"^(?:and|&)\s+", "", name).strip()
        if not name or len(name.split()) > 6 or re.search(r"[\d@:()]", name):
            return []
        result.append((name, mark))
    return result


def sup_block_pairs(soup):
    """(name, affiliations, starred) from a byline block whose names carry <sup> numbers and whose next <br>-lines
    each open with one of those numbers ("Jane Doe<sup>1,*</sup>, John Roe<sup>2</sup><br><sup>1</sup> Univ A<br>
    <sup>2</sup> Univ B"). Only a block that numbers every mark it uses."""
    for container in soup.find_all(["p", "div", "td"]):
        if not container.find("sup", recursive=True) or not container.find("br"):
            continue
        if container.find(["p", "div", "td", "table", "li"]):
            continue
        lines = _br_lines(container)
        if len(lines) < 2:
            continue
        names = _marked_byline(lines[0])
        if len(names) < 1:
            continue
        affs = {}
        for line in lines[1:]:
            if not line[0][1] or not _SUP_NUM.match(line[0][0]):
                break
            text = re.sub(r"\s+", " ", "".join(t for t, _ in line[1:])).strip(" ,;")
            if text:
                affs[_SUP_NUM.match(line[0][0]).group(1)] = text
        if not affs:
            continue
        pairs = []
        for name, mark in names:
            nums = re.findall(r"\d+", mark)
            if not nums or any(n not in affs for n in nums):
                break
            pairs.append((name, [affs[n] for n in nums], "*" in mark))
        else:
            return pairs
    return []

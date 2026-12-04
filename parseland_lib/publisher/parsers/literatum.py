"""Corresponding authors on Atypon Literatum pages: one rule for every site on the platform (oxjob #2220).

Literatum serves ~480 publisher sites (Wiley, T&F, Sage, AHA, APS Physiology, ASCE, ATS, APA Psychiatry, ...). Most
society sites have no parser of their own, so a parser that recognizes Literatum's author list (acs.py's ``ul.loa``,
aaas.py's ``div[property=author]``) wins without claiming the page, and it reads authors and affiliations but not the
note that names the corresponding author. Literatum renders that note in two templates:

- the older one: JATS ``<corresp>`` as ``.NLM_corresp`` (in ``div.NLM_author-notes`` or in an author's info card),
  or as an ``ul.author-notes`` item: "Correspondence to Dr Joseph C. Obunike, Division of ...", "Send correspondence
  to Dr. Thomas-Ollivier; e-mail: ...", "Address for reprint requests and other correspondence: M. C. Bellingham, ...";
- the 2022 "core" template: a footnote in ``section.core-authors-notes`` ("Corresponding author: W Janssens, ...",
  "Address correspondence to Atsushi Iguchi, ..."), or the label inside the author's own block
  (``div[property=author]``: ASCE writes "... Changsha 410114, China (corresponding author). Email: ...").

Only an explicit correspondence label counts (rubric label-v1): "Address reprint requests to Dr. X" alone, an e-mail
alone, or "To whom correspondence may be addressed. Email: ..." with no name mark no one here.
"""
import re

from parseland_lib.publisher.parsers.utils import _fold_name, name_position, raw_has, same_person

# Markers Literatum's page builder leaves in the page's assets and markup (as #2214's template census detects it)
_LITERATUM_MARKERS = ("/pb-assets/", "data-pb-dropzone", "/action/showCitFormats", "/wro/", "/templates/jsp/")

# A note that opens with an explicit correspondence label, then names the author
_NOTE_LABEL = re.compile(
    r"^[\W\d_★☆∗*†‡§]{0,6}(?:[a-z]\s*[).]\s*)?"  # a footnote symbol, number or letter: "*", "†", "☆", "1", "a)"
    r"(?:please\s+)?"
    r"(?:(?:send|address|direct)\s+(?:all\s+)?)?"
    r"(?:"
    r"(?:reprint\s+requests?\s+and\s+(?:other\s+)?)?correspondence"
    r"(?:\s+and\s+(?:requests?\s+for\s+reprints?|reprint\s+requests?))?"
    r"(?:\s+address)?"
    r"|address\s+for\s+(?:reprint\s+requests?\s+and\s+(?:other\s+)?)?correspondence"
    r"|corresponding\s+(?:authors?|address)"
    r"|correspond[êe]ncia"
    r")"
    r"(?:\s+(?:should|may|can)\s+be\s+(?:addressed|sent|directed))?"
    r"\s*(?:to\b\s*:?|:|\.)\s*",
    re.I,
)
_EXPLICIT_CORRESP_PREFIX = re.compile(r"^[\W\d_★☆∗*†‡§]{0,4}(?:correspondence|corresponding\s+authors?)\b[:.\s]*", re.I)
_IS_CORRESP_SENT = re.compile(
    r"^[\W\d_★☆∗*†‡§]{0,4}(.{2,90}?)\s+is\s+(?:the\s+)?corresponding\s+author\b", re.I
)
_DATA_AVAIL_PROSE = re.compile(
    r"\b(?:on\s+reasonable\s+request|upon\s+(?:reasonable\s+)?request|available\s+from\s+the\s+corresponding|"
    r"data\s+availab|materials?\s+(?:are|is)\s+available|contact\s+the\s+corresponding)\b",
    re.I,
)
_TITLES = re.compile(r"^(?:(?:dr|drs|prof|professor|mr|mrs|ms|mx|miss|asst|assoc)\b\.?\s*)+", re.I)
_OWN_LABEL = re.compile(r"\bcorresponding\s+author\b", re.I)
_HEAD_SPLIT = re.compile(r";\s*|\band\s+|(?:\)|@[\w.-]+|\[?email\s*protected\]?|\(email\s*protected\))[.,;\s]+", re.I)
_EMAIL_RE = re.compile(r"([\w.+-]+)@[\w-]+(?:\.[\w-]+)+")
_GENERIC_CHROME_TAGS = {"nav", "footer", "aside", "script", "style", "noscript"}
_GENERIC_CHROME_CLASS = re.compile(
    r"\b(?:nav|navbar|sidebar|footer|related|recommend|citation|references?|biblio|share|social|menu|cookie|modal)\b",
    re.I,
)


def is_literatum_page(content):
    return any(raw_has(content, m) for m in _LITERATUM_MARKERS)


def _text(tag):
    return re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()


def _literatum_icon_names(soup):
    """Author names marked with an envelope icon (i.icon-mail / i.icon-mail_outline) in a Literatum byline when
    strictly fewer than all authors of >=2 carry it."""
    # Pattern 1: ul.loa > li (e.g. Hogrefe, society Literatum sites)
    for ul in soup.select("ul.loa"):
        items = ul.find_all("li", recursive=False)
        if len(items) < 2:
            continue
        with_icon = [li for li in items if li.select_one("i.icon-mail, i.icon-mail_outline")]
        if 0 < len(with_icon) < len(items):
            out = []
            for li in with_icon:
                # Prefer direct author link/span text, avoiding info-card popup dumps
                btn = li.select_one("a.author-name, a[href*='author'], a.w-slide__btn, span.hlFld-ContribAuthor")
                cand = _text(btn) if btn else _text(li)
                cand = cand.strip(" ,;*†‡")
                if cand and len(cand) <= 80 and cand not in out:
                    out.append(cand)
            if out:
                return out
    # Pattern 2: a.author-name carrying i.icon-mail_outline / i.icon-mail (e.g. Wiley) or i.icon-Email
    links = soup.select("a.author-name")
    if links:
        all_names = []
        mail_names = []
        email_cap_names = []
        for a in links:
            nm = _text(a).strip(" ,;*†‡")
            if not nm or len(nm) > 80:
                continue
            if nm not in all_names:
                all_names.append(nm)
            if a.select_one("i.icon-mail, i.icon-mail_outline") and nm not in mail_names:
                mail_names.append(nm)
            if a.select_one("i.icon-Email") and nm not in email_cap_names:
                email_cap_names.append(nm)
        if len(all_names) >= 2 and 0 < len(mail_names) < len(all_names):
            return mail_names
        if email_cap_names and (len(all_names) == 1 or len(email_cap_names) < len(all_names)):
            return email_cap_names
    return []


def literatum_corresponding_marks(soup):
    """What a Literatum page says about its corresponding author, or None: {"names": clean names the core template's
    author blocks label, "heads": the text that follows each correspondence note's label, "icon_names": byline
    envelope-icon author names}. Read it before the parsers run (the fulltext step changes the soup)."""
    names = []
    for block in soup.select("section.core-authors div[property=author]"):
        given = block.select_one("[property=givenName]")
        family = block.select_one("[property=familyName]")
        if not family or not _OWN_LABEL.search(_text(block)):
            continue
        name = " ".join(t for t in (_text(given) if given else "", _text(family)) if t)
        if name and name not in names:
            names.append(name)
    heads = []
    note_sel = (
        ".NLM_corresp, section.core-authors-notes [role=doc-footnote], ul.author-notes > li, "
        "div.correspondingAuthor, div.NLM_author-notes, [role=doc-footnote], div.author-info p, "
        "div.section__body, div.section__body p"
    )
    for note in soup.select(note_sel):
        text = _text(note)
        if not text or len(text) > 800:
            continue
        m = _NOTE_LABEL.match(text)
        if not m:
            continue
        head = text[m.end():m.end() + 240]
        if head and head not in heads:
            heads.append(head)
    icon_names = _literatum_icon_names(soup) if not names and not heads else []
    if not names and not heads and not icon_names:
        return None
    return {"names": names, "heads": heads, "icon_names": icon_names}


def _surname_tokens(name):
    tokens = _fold_name(name.split(",")[0] if "," in name else name.split()[-1] if name.split() else "").split()
    return [t for t in tokens if len(t) >= 3]


def _author_in_head(author_names, head):
    """The one author a note's head names first ("Dr Joseph C. Obunike, Division of ...", "M. C. Bellingham, School of
    ...", "Dr. Thomas-Ollivier; e-mail: ..."), or None."""
    head = _TITLES.sub("", head.strip())
    if not head:
        return None
    found = sorted((p, n) for n in author_names if (p := name_position(n, head)) is not None)
    if found and found[0][0] <= 12 and (len(found) == 1 or found[1][0] > found[0][0]):
        return found[0][1]
    # "Dr. Thomas-Ollivier": the surname alone, right after the label and its title (never an email local part)
    if _EMAIL_RE.match(head):
        return None
    lead = _fold_name(head).split()[:4]
    hits = []
    for n in author_names:
        sur = _surname_tokens(n)
        if sur and lead[:len(sur)] == sur:
            hits.append(n)
    return hits[0] if len(hits) == 1 else None


def _authors_in_head(author_names, head):
    """All authors named directly in a correspondence note head (supports co-corresponding lists like
    'Alice Smith (...); Bob Jones (...)')."""
    picked = []
    first = _author_in_head(author_names, head)
    if first:
        picked.append(first)
    parts = _HEAD_SPLIT.split(head)
    if len(parts) > 1:
        for part in parts:
            part = part.strip(" ,;.")
            if not part:
                continue
            n = _author_in_head(author_names, part)
            if n and n not in picked:
                picked.append(n)
    return picked


def _author_from_email(author_names, text, mailtos=()):
    """Match an email address in a correspondence note to the UNIQUE parsed author whose surname appears in its local
    part (e.g. 'a.b.smith@...' -> 'Alice B. Smith', 'jdoe@...' -> 'Jane Doe')."""
    locals_ = []
    for href in mailtos:
        addr = href[7:].split("?", 1)[0].strip()
        if "@" in addr:
            locals_.append(addr.split("@", 1)[0])
    for m in _EMAIL_RE.finditer(text):
        loc = m.group(1)
        if loc not in locals_:
            locals_.append(loc)
    picked = []
    for loc in locals_:
        loc_low = _fold_name(loc.replace("_", " ").replace(".", " ").replace("-", " "))
        loc_tokens = [t for t in loc_low.split() if t]
        loc_flat = re.sub(r"[^a-z]", "", loc.lower())
        if len(loc_flat) < 3:
            continue
        hits = []
        for n in author_names:
            if "," in n:
                last, given = n.split(",", 1)
            else:
                toks = n.split()
                last, given = (toks[-1], " ".join(toks[:-1])) if len(toks) > 1 else (n, "")
            sur_flat = re.sub(r"[^a-z]", "", _fold_name(last))
            sur_toks = [t for t in _fold_name(last).split() if len(t) >= 3]
            giv_toks = [t for t in _fold_name(given).split() if t]
            matched = False
            if len(sur_flat) >= 4 and sur_flat in loc_flat:
                matched = True
            elif any(len(st) >= 4 and st in loc_flat for st in sur_toks):
                matched = True
            elif len(sur_flat) == 3 and (sur_flat in loc_tokens or (
                sur_flat in loc_flat and giv_toks and (
                    any(len(g) >= 3 and g in loc_flat for g in giv_toks)
                    or loc_flat.startswith(giv_toks[0][0])
                )
            )):
                matched = True
            if matched:
                hits.append(n)
        if len(hits) == 1 and hits[0] not in picked:
            picked.append(hits[0])
    return picked


def pick_literatum_corresponding(author_names, marks):
    """Names among author_names that literatum_corresponding_marks marks as corresponding. A label on every one of two
    or more authors marks no one."""
    if not marks or not author_names:
        return []
    picked = [n for n in author_names if any(same_person(n, m) for m in marks["names"])]
    if not picked:
        for head in marks["heads"]:
            for n in _authors_in_head(author_names, head):
                if n not in picked:
                    picked.append(n)
    if not picked and marks.get("icon_names"):
        picked = [n for n in author_names if any(same_person(n, m) for m in marks["icon_names"])]
    if len(author_names) > 1 and len(picked) == len(author_names):
        return []
    return picked


def _in_generic_chrome(tag):
    cur = tag
    while cur is not None and getattr(cur, "name", None) not in (None, "body", "html", "[document]"):
        if cur.name in _GENERIC_CHROME_TAGS:
            return True
        cls = " ".join(cur.get("class") or [])
        cid = cur.get("id") or ""
        if _GENERIC_CHROME_CLASS.search(f"{cls} {cid}"):
            # Don't treat correspondence/author-note classes as chrome
            if not re.search(r"corresp|author|footnote|note", f"{cls} {cid}", re.I):
                return True
        cur = cur.parent
    return False


def generic_corresponding_names(soup, author_names, lp_content):
    """Generic fallback reader for explicit correspondence notes across non-platform pages.
    Called only when no author has been marked corresponding yet. Byte-gated on 'orrespond'/'orresp'."""
    if not author_names or not any(raw_has(lp_content, k) for k in ("orrespond", "ORRESPOND", "orresp")):
        return []
    candidates = []  # (head_text, mailtos, allow_email_fallback)
    seen_heads = set()

    def _add(head, mailtos, allow_email=True):
        h = head.strip()[:260]
        if h and h not in seen_heads:
            seen_heads.add(h)
            candidates.append((h, mailtos, allow_email))

    # 1. Explicit correspondence-classed containers
    for el in soup.select("corresp, .corresp, .correspondence, .author-correspondence, .correspondingAuthor, .corresponding-author"):
        if _in_generic_chrome(el):
            continue
        text = _text(el)
        if not text or len(text) > 600 or _DATA_AVAIL_PROSE.search(text):
            continue
        mailtos = [a.get("href", "") for a in el.select("a[href^='mailto:']")]
        m = _NOTE_LABEL.match(text) or _EXPLICIT_CORRESP_PREFIX.match(text)
        head = text[m.end():] if m else text
        _add(head, mailtos, allow_email=True)

    # 2. Leaf-ish blocks with explicit correspondence label (at start, after <br>, or "<Name> is corresponding author")
    for tag in soup.find_all(["p", "div", "span", "li", "dd", "td"]):
        if tag.find(["p", "div", "li", "table", "section", "article"]):
            continue
        text = _text(tag)
        if not text or len(text) > 4000:
            continue
        low = text.lower()
        if "correspond" not in low and "corresp" not in low:
            continue
        if _DATA_AVAIL_PROSE.search(text) or _in_generic_chrome(tag):
            continue
        mailtos = [a.get("href", "") for a in tag.select("a[href^='mailto:']")]
        m = _NOTE_LABEL.match(text)
        if m:
            _add(text[m.end():], mailtos, allow_email=True)
            continue
        if len(text) <= 800:
            ms = _IS_CORRESP_SENT.match(text)
            if ms:
                _add(ms.group(1), mailtos, allow_email=True)
                continue
        # Inline after <br> (e.g. DovePress affiliations + "<br><br>Correspondence: Author Name...")
        if tag.find("br"):
            raw_html = str(tag)
            for seg_html in re.split(r"<br\s*/?>", raw_html, flags=re.I):
                seg = re.sub(r"<[^>]+>", " ", seg_html)
                seg = re.sub(r"\s+", " ", seg).strip()
                if not seg or "correspond" not in seg.lower():
                    continue
                m2 = _NOTE_LABEL.match(seg)
                if m2:
                    _add(seg[m2.end():], mailtos, allow_email=True)

    picked = []
    for head, mailtos, _ in candidates:
        for n in _authors_in_head(author_names, head):
            if n not in picked:
                picked.append(n)
    if not picked:
        for head, mailtos, allow_email in candidates:
            if not allow_email:
                continue
            for n in _author_from_email(author_names, head, mailtos):
                if n not in picked:
                    picked.append(n)
    if len(author_names) > 1 and len(picked) == len(author_names):
        return []
    return picked

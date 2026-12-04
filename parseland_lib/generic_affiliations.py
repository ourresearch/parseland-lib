"""Fast-path-gated generic and multi-platform author/affiliation enrichers.

Provides:
1. ``fallback_template_authors(soup, lp_content)``: reads authors from well-defined
   publishing platform templates when no parser or meta/JSON-LD reader found any.
2. ``enrich_template_affiliations(soup, lp_content, authors)``: fills affiliations
   (and corresponding marks where explicit) from well-defined platform templates
   when authors were already found but none carry affiliations yet.

Every branch is gated on a cheap raw-bytes substring check so pages from other
platforms pay zero DOM work.
"""
import copy
import html as _html
import json
import re

from bs4 import BeautifulSoup

from parseland_lib.publisher.parsers.utils import raw_has as _has, same_person


def _clean(text):
    return " ".join((text or "").split())


def _match_author_indices(authors, name):
    """Return indices of authors matching ``name`` via same_person."""
    if not name:
        return []
    hits = [i for i, a in enumerate(authors) if same_person(a["name"], name)]
    return hits


def _apply_aff_map(authors, pairs, *, overwrite_corr=False):
    """Attach (name, affs, is_corr) tuples to parsed ``authors`` in place.

    Matches by ``same_person`` first; falls back to positional matching only when
    counts match and every position matches or no name-based match occurred.
    """
    if not pairs or not authors:
        return False
    matched_any = False
    any_corr = any(c is True for _, _, c in pairs)
    used_indices = set()

    for name, affs, is_corr in pairs:
        affs = [a for a in affs if a]
        hits = [i for i in _match_author_indices(authors, name) if i not in used_indices]
        if not hits:
            hits = _match_author_indices(authors, name)
        if not hits:
            continue
        idx = hits[0]
        used_indices.add(idx)
        if affs and not any(a.get("name", "").strip() for a in (authors[idx]["affiliations"] or [])):
            authors[idx]["affiliations"] = [{"name": a} for a in affs]
            matched_any = True
        if is_corr is True and (overwrite_corr or authors[idx].get("is_corresponding") is not True):
            authors[idx]["is_corresponding"] = True
            matched_any = True

    if any_corr and not any(a.get("is_corresponding") is True for a in authors):
        pass
    elif any_corr:
        for a in authors:
            if a.get("is_corresponding") is None:
                a["is_corresponding"] = False
    return matched_any


def _parse_sup_nums(text):
    return re.findall(r"\d+", text or "")


def _split_numbered_sup_block(container):
    """Parse a container holding ``<sup>1</sup>Affil 1 ... <sup>2</sup>Affil 2 ...`` into {num: aff}."""
    aff_map = {}
    if container is None:
        return aff_map
    cur_keys = []
    cur_parts = []

    def _flush():
        nonlocal cur_keys, cur_parts
        txt = _clean(" ".join(cur_parts)).strip(" ;,")
        if cur_keys and txt:
            for k in cur_keys:
                aff_map[k] = txt
        cur_keys = []
        cur_parts = []

    for node in container.descendants:
        if getattr(node, "name", None) == "sup":
            tok = _clean(node.get_text())
            nums = _parse_sup_nums(tok)
            if nums and len(tok) <= 10:
                _flush()
                cur_keys = nums
        elif isinstance(node, str) and node.parent and node.parent.name != "sup":
            t = _clean(node)
            if t and cur_keys:
                cur_parts.append(t)
    _flush()
    return aff_map


# ---------------------------------------------------------------------------
# 1. Fallback authors when no parser or meta reader found any
# ---------------------------------------------------------------------------

_TITLE_PREFIX_RE = re.compile(
    r"^(?:(?:Author|Authors|By|Verfasst\s+von|Autor(?:en)?|Auteur(?:s)?)\s*[:：]\s*|"
    r"(?:By|Verfasst\s+von)\s+)+",
    re.I,
)
_HONORIFIC_RE = re.compile(
    r"^(?:(?:Prof(?:essor)?|Dr\.?\s*-?\s*Ing|Dr\.?\s*rer\.?\s*nat|Dr\.?\s*med|Dr\.?\s*phil|Dr|Mr|Mrs|Ms|Miss)\.?\s+)+",
    re.I,
)


def _clean_person_name(name):
    name = _clean(name)
    name = _TITLE_PREFIX_RE.sub("", name).strip()
    # Strip trailing superscript digits / asterisks / correspondence markers
    name = re.sub(r"[\s,*†‡§#]+$", "", name).strip()
    name = re.sub(r"(?<=[A-Za-zÀ-ÿ])\d+(?:,\d+)*$", "", name).strip()
    stripped = _HONORIFIC_RE.sub("", name).strip()
    if stripped and len(stripped.split()) >= 2:
        name = stripped
    return _flip_last_first(name)


def _split_author_string(text):
    """Split a comma/semicolon/pipe/and-separated author string into individual cleaned names."""
    text = _TITLE_PREFIX_RE.sub("", _clean(text)).strip()
    if not text:
        return []
    # Pipe-separated (e.g. "Author A | Author B * | Author C")
    if "|" in text:
        parts = [p.strip() for p in text.split("|") if p.strip()]
    elif ";" in text:
        parts = [p.strip() for p in text.split(";") if p.strip()]
    elif "," in text:
        raw_parts = [p.strip() for p in text.split(",") if p.strip()]
        # Don't split a single "Last, First" name
        if len(raw_parts) == 2 and all(len(p.split()) == 1 for p in raw_parts):
            parts = [text]
        else:
            parts = []
            for p in raw_parts:
                # Split trailing "and Name"
                sub = re.split(r"\s+\band\b\s+|\s*&\s*", p, flags=re.I)
                parts.extend(s.strip() for s in sub if s.strip())
    elif re.search(r"\s+\band\b\s+", text, re.I):
        parts = [p.strip() for p in re.split(r"\s+\band\b\s+", text, flags=re.I) if p.strip()]
    else:
        parts = [text]
    out = []
    for p in parts:
        is_corr = "*" in p
        nm = _clean_person_name(p)
        if nm and not re.match(r"^(?:Published|DOI|http|Received|Accepted)\b", nm, re.I):
            out.append((nm, is_corr))
    return out


def _flip_last_first(name):
    """Turn 'Last, First' into 'First Last' when a single comma separates surname and given name."""
    name = _clean(name)
    if "," in name:
        parts = [p.strip() for p in name.split(",", 1)]
        if len(parts) == 2 and parts[0] and parts[1] and not re.match(r"^(?:Jr|Sr|II|III|IV|MD|PhD)\.?$", parts[1], re.I):
            return f"{parts[1]} {parts[0]}"
    return name


def fallback_template_authors(soup, lp_content, resolved_url=None):
    """Extract authors from recognized publisher templates when none were found."""
    # Spandidos Publications: <ul id="authorshipNames"><li>Name</li><li class="corresponding">Name</li></ul>
    if _has(lp_content, "authorshipNames"):
        ul = soup.find("ul", id="authorshipNames")
        if ul is not None:
            out = []
            any_corr = False
            for li in ul.find_all("li", recursive=False):
                nm = _clean(li.get_text(" ", strip=True)).strip(" ,;*†‡")
                if not nm:
                    continue
                is_corr = "corresponding" in (li.get("class") or [])
                if is_corr:
                    any_corr = True
                out.append({
                    "name": nm,
                    "affiliations": [],
                    "is_corresponding": True if is_corr else None,
                })
            if out:
                if any_corr:
                    for a in out:
                        if a["is_corresponding"] is None:
                            a["is_corresponding"] = False
                return out

    # JMIR Preprints: <div class="authors clearfix"><ul class="clearfix"><li>Name;</li></ul></div>
    if _has(lp_content, "citation-authorstring") and _has(lp_content, "authors clearfix"):
        ul = soup.select_one("div.authors.clearfix ul.clearfix")
        if ul is not None:
            out = []
            for li in ul.find_all("li", recursive=False):
                nm = _clean(li.get_text(" ", strip=True)).strip(" ,;")
                if nm:
                    out.append({"name": nm, "affiliations": [], "is_corresponding": None})
            if out:
                return out

    # Deutsches Aerzteblatt: <h4><span class="author"><a href="...autor=...">Name</a></span></h4>
    if _has(lp_content, "archivAutor=") or _has(lp_content, "suche?autor="):
        links = soup.select('span.author a[href*="autor="], span.author a[href*="archivAutor="]')
        if links:
            out = []
            seen = set()
            for a in links:
                nm = _clean(a.get_text(" ", strip=True)).strip(" ,;")
                if nm and nm not in seen:
                    seen.add(nm)
                    out.append({"name": nm, "affiliations": [], "is_corresponding": None})
            if out:
                return out

    # Cell Press / Elsevier RDFa collab author: <span property="author" typeof="Person"><a href="#collab..."><span property="name">...</span></a></span>
    if _has(lp_content, 'property="author"') and _has(lp_content, 'property="name"') and _has(lp_content, "#collab"):
        out = []
        seen = set()
        for el in soup.select('[property="author"][typeof="Person"]'):
            nm_el = el.find(attrs={"property": "name"})
            nm = _clean(nm_el.get_text(" ", strip=True)) if nm_el else ""
            if nm and nm not in seen:
                seen.add(nm)
                out.append({"name": nm, "affiliations": [], "is_corresponding": None})
        if out:
            return out

    # Frontiers Research Topics magazine pages: JSON-LD "editor" list with Person name + Organization affiliation
    if resolved_url and "frontiersin.org/research-topics/" in resolved_url.lower() and _has(lp_content, "ld+json"):
        raw_bytes = lp_content.encode("utf-8", "replace") if isinstance(lp_content, str) else lp_content
        for m in re.finditer(rb'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', raw_bytes, re.I | re.S):
            if b'"editor"' not in m.group(1):
                continue
            try:
                data = json.loads(m.group(1).decode("utf-8", "replace"))
            except Exception:
                continue
            objs = data if isinstance(data, list) else [data]
            for obj in objs:
                if not isinstance(obj, dict):
                    continue
                eds = obj.get("editor")
                if isinstance(eds, dict):
                    eds = [eds]
                if not isinstance(eds, list):
                    continue
                out = []
                for ed in eds:
                    if not isinstance(ed, dict):
                        continue
                    if (ed.get("jobTitle") or "").strip().lower() == "topic coordinator":
                        continue
                    nm = _clean(ed.get("name") or "")
                    if not nm:
                        continue
                    affs = []
                    raw_aff = ed.get("affiliation")
                    if isinstance(raw_aff, dict):
                        raw_aff = [raw_aff]
                    if isinstance(raw_aff, list):
                        for af in raw_aff:
                            anm = _clean(af.get("name") if isinstance(af, dict) else str(af))
                            if anm and anm not in affs:
                                affs.append(anm)
                    out.append({"name": nm, "affiliations": affs, "is_corresponding": None})
                if out:
                    return out

    # JATS / JSTOR book chapter contributor group: div.contrib.contrib-type-author > span.name
    if _has(lp_content, "contrib-type-author"):
        out = []
        seen = set()
        for div in soup.select("div.contrib.contrib-type-author"):
            nm_el = div.select_one("span.name") or div
            nm = _clean(nm_el.get_text(" ", strip=True)).strip(" ,;")
            if nm and nm not in seen:
                seen.add(nm)
                out.append({"name": nm, "affiliations": [], "is_corresponding": None})
        if out:
            return out

    # Cairn modern book pages: header author list ul.font-serif.font-bold.mb-1 a[href*="publications-de-"]
    if _has(lp_content, "cairn.info") and _has(lp_content, "publications-de-"):
        hdr_ul = soup.select_one("ul.font-serif.font-bold.mb-1")
        if hdr_ul is not None:
            out = []
            seen = set()
            for a in hdr_ul.select('a[href*="publications-de-"]'):
                nm = _clean(a.get_text(" ", strip=True)).strip(" ,;")
                if nm and nm not in seen:
                    seen.add(nm)
                    out.append({"name": nm, "affiliations": [], "is_corresponding": None})
            if out:
                return out

    # OSTI Award DOI Service: Investigator / Co-Investigator blocks with <span class="name"> + <ol> ROR affiliations
    if _has(lp_content, "award-doi-service") and _has(lp_content, "Investigator:"):
        out = []
        seen = set()
        for lbl in soup.find_all("span", class_="name"):
            ltxt = _clean(lbl.get_text(" ", strip=True))
            if not re.search(r"Investigator:$", ltxt):
                continue
            hdr_div = lbl.parent
            body_div = hdr_div.find_next_sibling("div") if hdr_div else None
            if body_div is None:
                continue
            ol = body_div.find("ol") or body_div.find_next("ol")
            org_list = []
            if ol is not None:
                for li in ol.find_all("li", recursive=False):
                    a_tag = li.find("a")
                    if a_tag is not None:
                        # exclude nested <sup> badges
                        a_copy = copy.copy(a_tag)
                        for s in a_copy.find_all("sup"):
                            s.decompose()
                        org_list.append(_clean(a_copy.get_text(" ", strip=True)))
                    else:
                        org_list.append(_clean(li.get_text(" ", strip=True)))
            for sp in body_div.find_all("span", class_="name"):
                sup = sp.find("sup")
                nums = _parse_sup_nums(sup.get_text()) if sup else []
                sp_copy = copy.copy(sp)
                for tag in sp_copy.find_all(["sup", "a", "img"]):
                    tag.decompose()
                nm = _flip_last_first(sp_copy.get_text(" ", strip=True).strip(" ,;"))
                if not nm or nm.endswith(":") or nm in seen:
                    continue
                seen.add(nm)
                affs = []
                for num in nums:
                    idx = int(num) - 1
                    if 0 <= idx < len(org_list) and org_list[idx] and org_list[idx] not in affs:
                        affs.append(org_list[idx])
                out.append({"name": nm, "affiliations": affs, "is_corresponding": None})
        if out:
            return out

    # LWW wkhealth_authors meta tag fallback when citation_author is absent
    if _has(lp_content, "wkhealth_authors"):
        meta = soup.find("meta", attrs={"name": "wkhealth_authors"})
        val = (meta.get("content") or "").strip() if meta else ""
        if val:
            out = []
            for part in re.split(r"\s*;\s*", val):
                nm = _flip_last_first(part)
                if nm:
                    out.append({"name": nm, "affiliations": [], "is_corresponding": None})
            if out:
                return out

    # Beck eLibrary / Inlibra issue TOC matched by exact requested chapter/article DOI in resolved_url
    if resolved_url and _has(lp_content, "pl-contents__item"):
        m_doi = re.search(r"(10\.\d{4,9}/\S+)", resolved_url)
        if m_doi:
            req_doi = m_doi.group(1).rstrip("/").lower()
            for li in soup.select("li.pl-contents__item[data-doi]"):
                if (li.get("data-doi") or "").strip().lower() == req_doi:
                    span = li.select_one(".pl-contents__authors")
                    if span is not None:
                        raw_auth = _clean(span.get("title") or span.get_text(" ", strip=True))
                        parts = [p.strip() for p in re.split(r"\s*,\s*|\s*;\s*", raw_auth) if p.strip()]
                        if parts and all(len(p.split()) >= 2 for p in parts):
                            return [{"name": p, "affiliations": [], "is_corresponding": None} for p in parts]
                    break

    # Meta-embedded JSON-LD (<meta name="application/ld+json" content="...">, e.g. ResearchHub)
    if _has(lp_content, 'name="application/ld+json"') or _has(lp_content, "name='application/ld+json'"):
        m_ld = soup.find("meta", attrs={"name": "application/ld+json"})
        if m_ld and (m_ld.get("content") or "").strip():
            try:
                data = json.loads(m_ld["content"])
            except Exception:
                data = None
            if isinstance(data, dict) and data.get("author"):
                raw_a = data["author"]
                if isinstance(raw_a, (dict, str)):
                    raw_a = [raw_a]
                out = []
                for a in raw_a if isinstance(raw_a, list) else []:
                    nm = _clean(a.get("name") if isinstance(a, dict) else str(a))
                    if nm:
                        out.append({"name": nm, "affiliations": [], "is_corresponding": None})
                if out:
                    return out

    # Single article-level <ul class="authors"><li>...</li></ul>
    if _has(lp_content, "authors"):
        uls = [
            u for u in soup.select("ul.authors")
            if not u.find_parent(["nav", "footer", "aside", "li"])
            and u.find("li", recursive=False) is not None
        ]
        if len(uls) == 1:
            out = []
            for li in uls[0].find_all("li", recursive=False):
                # Strip nested affiliation/orcid sub-blocks if any
                li_copy = copy.copy(li)
                for sub in li_copy.select(".affiliation, .orcid, sup"):
                    sub.decompose()
                nm = _clean_person_name(li_copy.get_text(" ", strip=True))
                if nm:
                    out.append({"name": nm, "affiliations": [], "is_corresponding": None})
            if out:
                return out

    # Chinese medical journal metadata table: <tr><td>第一作者：</td><td>Name</td></tr>
    if _has(lp_content, "第一作者"):
        for tr in soup.find_all("tr"):
            cells = tr.find_all(["th", "td"], recursive=False)
            if len(cells) >= 2 and re.search(r"第一作者\s*[：:]?$", _clean(cells[0].get_text(" ", strip=True))):
                nm = _clean(cells[1].get_text(" ", strip=True))
                if nm and len(nm) <= 40:
                    return [{"name": nm, "affiliations": [], "is_corresponding": None}]

    # Definition list <dl><dt>Author</dt><dd>...</dd></dl>
    if _has(lp_content, "<dt"):
        for dt in soup.find_all("dt"):
            if dt.find_parent(["nav", "footer", "aside"]):
                continue
            if re.fullmatch(r"(?:author|authors|creator|creators|autor|autoren|auteur|auteurs)\s*:?", _clean(dt.get_text(" ", strip=True)), re.I):
                dd = dt.find_next_sibling("dd")
                if dd is not None:
                    vals = [_clean(v.get_text(" ", strip=True)) for v in dd.select("div.metadata-value, li")]
                    vals = [v for v in vals if v] or [_clean(dd.get_text(" ", strip=True))]
                    out = []
                    for v in vals:
                        nm = _clean_person_name(v)
                        if nm:
                            out.append({"name": nm, "affiliations": [], "is_corresponding": None})
                    if out:
                        return out

    # WordPress hAtom microformat: <span class="author vcard"> (skip nav/footer/aside)
    if _has(lp_content, "vcard"):
        vcards = [
            s for s in soup.select("span.author.vcard")
            if not s.find_parent(["nav", "footer", "aside"])
        ]
        if vcards:
            out = []
            seen = set()
            for vc in vcards:
                nm = _clean_person_name(vc.get_text(" ", strip=True))
                if nm and nm not in seen:
                    seen.add(nm)
                    out.append({"name": nm, "affiliations": [], "is_corresponding": None})
            if out:
                return out

    # Explicit single-article author blocks (excluding Thieme TOC articleDetails and PeerJ components)
    if _has(lp_content, "authorName") and not _has(lp_content, "articleDetails"):
        els = [
            e for e in soup.select("span.authorName")
            if not e.find_parent(["nav", "footer", "aside"])
        ]
        if els:
            out = []
            seen = set()
            for el in els:
                txt = _clean(el.get_text(" ", strip=True))
                if not txt or re.match(r"^(?:Published|DOI)\s*:", txt, re.I) or "et al" in txt.lower():
                    continue
                if "," in txt and len(els) <= 2:
                    for nm, _ in _split_author_string(txt):
                        if nm not in seen:
                            seen.add(nm)
                            out.append({"name": nm, "affiliations": [], "is_corresponding": None})
                else:
                    nm = _clean_person_name(txt)
                    if nm and nm not in seen:
                        seen.add(nm)
                        out.append({"name": nm, "affiliations": [], "is_corresponding": None})
            if out:
                return out

    # Drupal author fields (IIETA pipe-delimited with '*' corresponding, LPNU comma/line-delimited)
    if _has(lp_content, "field-name-field-author") or _has(lp_content, "views-field-field-authors-paper"):
        el = soup.select_one(
            "div.field-name-field-author-full, div.field-name-field-authors, div.views-field-field-authors-paper"
        )
        if el is not None:
            el_copy = copy.copy(el)
            for lbl in el_copy.select(".views-label, .field-label"):
                lbl.decompose()
            raw_txt = _clean(el_copy.get_text(" ", strip=True))
            # Handle multi-line/spaced author lists via <p>/<div> children if no delimiter
            items = [
                _clean(c.get_text(" ", strip=True))
                for c in el_copy.select("div.field-item, p, li")
                if _clean(c.get_text(" ", strip=True))
            ]
            if len(items) > 1:
                pairs = [(_clean_person_name(it), "*" in it) for it in items]
            else:
                pairs = _split_author_string(raw_txt)
            pairs = [(nm, ic) for nm, ic in pairs if nm]
            if pairs:
                any_corr = any(ic for _, ic in pairs)
                return [
                    {
                        "name": nm,
                        "affiliations": [],
                        "is_corresponding": (True if ic else False) if any_corr else None,
                    }
                    for nm, ic in pairs
                ]

    # Chinese art-authors block: <div class="art-authors">作者：Name 单位：Aff</div>
    if _has(lp_content, "art-authors"):
        el = soup.select_one("div.art-authors")
        if el is not None:
            txt = _clean(el.get_text(" ", strip=True))
            m_au = re.search(r"作者[：:]\s*([^\s单位]+(?:\s+[^\s单位]+)*?)(?:\s+单位[：:]\s*(.+))?$", txt)
            if m_au:
                au_str = m_au.group(1).strip()
                aff_str = (m_au.group(2) or "").strip()
                affs = [aff_str] if aff_str else []
                parts = [p.strip() for p in re.split(r"[,，、;；]+", au_str) if p.strip()]
                if parts:
                    return [{"name": p, "affiliations": list(affs), "is_corresponding": None} for p in parts]

    # Other unambiguous single-class article author containers (all verified 0-FP on dev)
    for marker, sel in (
        ("paper-authors", "p.paper-authors"),
        ("a-author", "span.a-author"),
        ("citation_author", "h3.citation_author"),
        ("content-contributor-author", "div.content-contributor-author"),
        ("authors-info-display", "p.authors-info-display"),
        ("product-detail-authors", "div.product-detail-authors"),
        ("component-article-authors", "div.component-article-authors"),
        ("article-authors", "div.article-authors"),
    ):
        if not _has(lp_content, marker):
            continue
        if marker == "article-authors" and _has(lp_content, "peerj.com"):
            continue
        el = soup.select_one(sel)
        if el is None or el.find_parent(["nav", "footer", "aside"]):
            continue
        txt = _clean(el.get_text(" ", strip=True))
        if not txt:
            continue
        # Strip leading "Author Pages " or trailing editor/org notes
        txt = re.sub(r"^Author\s+Pages\s+", "", txt, flags=re.I)
        if marker == "product-detail-authors":
            txt = txt.split(",")[0].strip()
        pairs = _split_author_string(txt)
        if pairs:
            return [{"name": nm, "affiliations": [], "is_corresponding": None} for nm, _ in pairs]

    return []


# ---------------------------------------------------------------------------
# 2. Platform-specific affiliation (+ corresponding) enrichers
# ---------------------------------------------------------------------------

def _enrich_authorea(soup, authors):
    """Authorea: div.author-popover-info with name, affiliations, and Corresponding Author."""
    pairs = []
    for box in soup.select("div.author-popover-info"):
        nm_el = box.select_one("div.author-popover-name")
        if nm_el is None:
            continue
        name = _clean(nm_el.get_text(" ", strip=True))
        aff_els = box.select("div.author-popover-affiliations")
        affs = []
        for ae in aff_els:
            txt = _clean(ae.get_text(" ", strip=True))
            if txt and txt not in affs:
                affs.append(txt)
        is_corr = any(
            "corresponding author" in _clean(p.get_text(" ", strip=True)).lower()
            for p in box.find_all("p")
        )
        pairs.append((name, affs, True if is_corr else None))
    return _apply_aff_map(authors, pairs)


def _enrich_pubfactory(soup, authors):
    """PubFactory / Sheridan: div.contributor-details-pop-up."""
    pairs = []
    for box in soup.select("div.contributor-details-pop-up"):
        nm_el = box.select_one("span.contributor-details-pop-up-name")
        aff_el = box.select_one("span.contributor-details-pop-up-affiliation")
        if nm_el is None or aff_el is None:
            continue
        name = _clean(nm_el.get_text(" ", strip=True))
        # Direct <affiliation> children
        aff_tags = aff_el.find_all("affiliation")
        affs = []
        if aff_tags:
            for at in aff_tags:
                txt = _clean(at.get_text(" ", strip=True))
                for part in re.split(r"\s*;\s*", txt):
                    part = part.strip(" .;")
                    if part and part not in affs:
                        affs.append(part)
        else:
            raw_txt = _clean(aff_el.get_text(" ", strip=True))
            raw_txt = re.split(r"Search\s+for\s+other\s+papers", raw_txt, maxsplit=1, flags=re.I)[0].strip()
            if raw_txt:
                # Handle combined "From the <Aff1> (Surname1, Surname2); and the <Aff2> (Surname3)."
                if re.match(r"^From\s+the\s+", raw_txt, re.I) and "(" in raw_txt:
                    clean_nm = re.sub(r",?\s+(?:Jr|Sr|II|III|IV)\.?$", "", name, flags=re.I).strip()
                    surname = clean_nm.split()[-1].lower() if clean_nm.split() else ""
                    clauses = re.split(r";\s*(?:and\s+)?|,\s+and\s+(?=the\s+)", raw_txt, flags=re.I)
                    for cl in clauses:
                        cl_s = re.sub(r"^From\s+the\s+", "", cl.strip(), flags=re.I)
                        cl_s = re.sub(r"^(?:and\s+)?(?:the\s+)?", "", cl_s, flags=re.I)
                        m_par = re.search(r"\(([^)]+)\)\s*\.?$", cl_s)
                        if m_par and surname and surname in m_par.group(1).lower():
                            inst = cl_s[:m_par.start()].strip(" ,;.")
                            if inst and inst not in affs:
                                affs.append(inst)
                else:
                    affs.append(raw_txt.strip(" ;"))
        if name and affs:
            pairs.append((name, affs, None))
    return _apply_aff_map(authors, pairs)


def _enrich_atypon_anchored(soup, authors):
    """Atypon Literatum anchored affiliations: div.accordion-tabbed__tab-mobile a[href^='#af'] -> li > a[name^='af']."""
    target_map = {}
    for anc in soup.select('a[name^="af"], a[name^="AF"]'):
        nm = anc.get("name")
        li = anc.find_parent(["li", "div", "p"])
        if not nm or li is None:
            continue
        parts = []
        for child in li.contents:
            if getattr(child, "name", None) in ("sup", "a"):
                continue
            t = child.get_text(" ", strip=True) if hasattr(child, "get_text") else str(child)
            if t.strip():
                parts.append(t.strip())
        aff = _clean(" ".join(parts)).strip(" ,;")
        if aff:
            target_map[nm] = aff
    if not target_map:
        return False
    pairs = []
    for tab in soup.select("div.accordion-tabbed__tab-mobile"):
        nm_el = tab.select_one("a.author-name")
        if nm_el is None:
            continue
        name = _clean(nm_el.get_text(" ", strip=True))
        affs = []
        for link in tab.select('a[href^="#af"], a[href^="#AF"]'):
            href = (link.get("href") or "").lstrip("#")
            if href in target_map and target_map[href] not in affs:
                affs.append(target_map[href])
        if name and affs:
            pairs.append((name, affs, None))
    return _apply_aff_map(authors, pairs)


def _enrich_atypon_author_layer(soup, authors):
    """Legacy Atypon div.authorLayer (e.g. ATS Journals): div.header + li span affiliations."""
    pairs = []
    for layer in soup.select("div.authorLayer"):
        hdr = layer.select_one("div.header")
        if hdr is None:
            continue
        name = _clean(hdr.get_text(" ", strip=True))
        affs = []
        for li in layer.find_all("li"):
            sp = li.find("span")
            txt = _clean((sp or li).get_text(" ", strip=True))
            txt = re.sub(r";\s*E-?mail.*$", "", txt, flags=re.I).strip(" ;")
            if txt and "search for articles" not in txt.lower() and txt not in affs:
                affs.append(txt)
        if name and affs:
            pairs.append((name, affs, None))
    return _apply_aff_map(authors, pairs)


def _enrich_atypon_expandable_nlm(soup, authors):
    """Atypon div.expandable-affiliations span.NLM_aff (e.g. JPS Journals)."""
    aff_els = soup.select("div.expandable-affiliations span.NLM_aff")
    if not aff_els:
        return False
    affs = [_clean(el.get_text(" ", strip=True)) for el in aff_els]
    affs = [a for a in affs if a]
    if len(affs) == 1:
        for a in authors:
            if not a["affiliations"]:
                a["affiliations"] = [{"name": affs[0]}]
        return True
    return False


def _enrich_atypon_modal_single(soup, authors):
    """ACP Journals modal__body: <b>Affiliations:</b><p>...</p> for single-author items."""
    if len(authors) != 1:
        return False
    for b in soup.select("div.modal__body b"):
        if _clean(b.get_text()).lower().rstrip(":") in ("affiliation", "affiliations"):
            p = b.find_next_sibling("p")
            if p is not None:
                aff = _clean(p.get_text(" ", strip=True))
                if aff:
                    authors[0]["affiliations"] = [{"name": aff}]
                    return True
    return False


def _enrich_fulltext_all_authors_aff(soup, authors):
    """ARRS / AJR: div.fulltext.affiliation div.aff starting with 'All authors:'."""
    aff_el = soup.select_one("div.fulltext.affiliation div.aff")
    if aff_el is None:
        return False
    parts = []
    for child in aff_el.contents:
        if getattr(child, "name", None) == "sup":
            continue
        t = child.get_text(" ", strip=True) if hasattr(child, "get_text") else str(child)
        if t.strip():
            parts.append(t.strip())
    txt = _clean(" ".join(parts))
    m = re.match(r"^All\s+authors\s*:\s*(.+)$", txt, re.I)
    if not m:
        return False
    aff = m.group(1).strip().rstrip(".")
    if aff:
        for a in authors:
            if not a["affiliations"]:
                a["affiliations"] = [{"name": aff}]
        return True
    return False


def _enrich_bootstrap_popover_authors(soup, authors):
    """Bone & Joint / Bootstrap 5 author popovers: data-bs-title + data-bs-content."""
    pairs = []
    for el in soup.select("[data-bs-title][data-bs-content]"):
        title_html = _html.unescape(el.get("data-bs-title") or "")
        body_html = _html.unescape(el.get("data-bs-content") or "")
        name = _clean(BeautifulSoup(title_html, "lxml").get_text(" ", strip=True))
        if not name:
            continue
        body_soup = BeautifulSoup(body_html, "lxml")
        affs = []
        for p in body_soup.find_all("p"):
            if p.find("a", href=re.compile(r"^mailto:", re.I)):
                continue
            txt = _clean(p.get_text(" ", strip=True))
            if not txt:
                continue
            # Skip pure role/job-title lines like "Orthopaedic Surgeon, Clinical Fellow"
            if re.search(
                r"\b(?:University|Hospital|Department|Institute|Centre|Center|College|School|Faculty|Clinic|Medical|Health|Academy|Research)\b",
                txt,
                re.I,
            ):
                if txt not in affs:
                    affs.append(txt)
        if affs:
            pairs.append((name, affs, None))
    return _apply_aff_map(authors, pairs)


def _enrich_philpapers(soup, authors):
    """PhilPapers / PhilArchive: a.profile-link + sibling div.affil."""
    pairs = []
    for link in soup.select("a.profile-link"):
        aff_el = link.find_next_sibling("div", class_="affil")
        if aff_el is None:
            continue
        name = _clean(link.get_text(" ", strip=True))
        aff = _clean(aff_el.get_text(" ", strip=True))
        if name and aff:
            pairs.append((name, [aff], None))
    return _apply_aff_map(authors, pairs)


def _enrich_iated(soup, authors):
    """IATED Digital Library: a.result_author + sup + div#instituciones."""
    inst_div = soup.find("div", id="instituciones")
    if inst_div is None:
        return False
    aff_map = _split_numbered_sup_block(inst_div)
    if not aff_map:
        # Unnumbered single shared institution
        lines = [_clean(s) for s in inst_div.stripped_strings if _clean(s)]
        if len(lines) == 1:
            for a in authors:
                if not a["affiliations"]:
                    a["affiliations"] = [{"name": lines[0]}]
            return True
        return False
    pairs = []
    for a_el in soup.select('a[class*="result_author"]'):
        name = _clean(a_el.get_text(" ", strip=True))
        keys = []
        sib = a_el.next_sibling
        while sib is not None:
            if getattr(sib, "name", None) == "sup":
                keys.extend(_parse_sup_nums(sib.get_text()))
                sib = sib.next_sibling
                continue
            if getattr(sib, "name", None) in ("a", "span", "img") and not _clean(sib.get_text()):
                sib = sib.next_sibling
                continue
            if isinstance(sib, str) and not sib.strip(", "):
                sib = sib.next_sibling
                continue
            break
        affs = [aff_map[k] for k in keys if k in aff_map]
        if name and affs:
            pairs.append((name, affs, None))
    return _apply_aff_map(authors, pairs)


def _enrich_doiserbia(soup, authors):
    """doiSerbia: span#ContentPlaceHolder1_ArticleDetails2_labelArticleAuthors."""
    span = soup.find("span", id=re.compile(r"labelArticleAuthors$", re.I))
    if span is None:
        return False
    pairs = []
    for bold in span.select('span[style*="bold"], b, strong'):
        name = _clean(bold.get_text(" ", strip=True))
        if not name:
            continue
        # Affiliation follows immediately in parentheses: " (Affiliation), email"
        after = ""
        sib = bold.next_sibling
        while sib is not None and getattr(sib, "name", None) != "br":
            if getattr(sib, "name", None) in ("span", "b", "strong") and "bold" in (sib.get("style") or ""):
                break
            after += sib.get_text(" ") if hasattr(sib, "get_text") else str(sib)
            sib = sib.next_sibling
        m = re.search(r"\(([^()]+)\)", after)
        if m:
            aff = _clean(m.group(1))
            if aff:
                pairs.append((name, [aff], None))
    return _apply_aff_map(authors, pairs)


def _enrich_elife(soup, authors):
    """eLife reviewed preprints (li.author-list__author) and peer-review pages (ol.institution_list)."""
    # 1. Reviewed preprint per-author list
    author_lis = soup.select("li.author-list__author")
    if author_lis:
        # Canonical individual institutions list helps split comma-joined multi-affiliations
        canon_insts = [
            _clean(li.get_text(" ", strip=True)).rstrip(";")
            for li in soup.select("ol.institutions-list li.institutions-list__item")
            if _clean(li.get_text(" ", strip=True))
        ]
        pairs = []
        for li in author_lis:
            nm_el = li.select_one("h4.author-list__author_name")
            aff_el = li.select_one("div.author-list__affiliations")
            if nm_el is None:
                continue
            name = _clean(nm_el.get_text(" ", strip=True))
            affs = []
            if aff_el is not None:
                raw_aff = _clean(aff_el.get_text(" ", strip=True))
                if raw_aff:
                    if canon_insts:
                        # Match known canonical institutions in order
                        rem = raw_aff
                        matched = []
                        for ci in canon_insts:
                            if ci in rem:
                                matched.append(ci)
                                rem = rem.replace(ci, "", 1).strip(" ,;")
                        affs = matched if (matched and not rem) else [raw_aff]
                    else:
                        affs = [raw_aff]
            is_corr = li.select_one("strong.author-list__email--heading") is not None
            pairs.append((name, affs, True if is_corr else None))
        if _apply_aff_map(authors, pairs):
            return True

    # 2. Classic eLife header ol.institution_list (only when no per-author list exists)
    inst_lis = soup.select("ol.institution_list li.institution_list_item span.institution")
    if inst_lis:
        affs = []
        for sp in inst_lis:
            txt = _clean(sp.get_text(" ", strip=True)).rstrip(" ;")
            if txt and txt not in affs:
                affs.append(txt)
        if affs:
            for a in authors:
                if not a["affiliations"]:
                    a["affiliations"] = [{"name": x} for x in affs]
            return True
    return False


def _enrich_termedia(soup, authors):
    """Termedia: div.dAuthors + div.dAffiliations ol li[value]."""
    aff_map = {}
    for li in soup.select("div.dAffiliations ol li"):
        val = str(li.get("value") or "").strip()
        txt = _clean(li.get_text(" ", strip=True))
        if val and txt:
            aff_map[val] = txt
    if not aff_map:
        return False
    pairs = []
    for auth_div in soup.select("div.dAuthors div.dAuthor"):
        name = _clean(auth_div.get_text(" ", strip=True))
        aff_sup = auth_div.find_next_sibling("div", class_="dAuthorAff")
        keys = _parse_sup_nums(aff_sup.get_text()) if aff_sup is not None else []
        affs = [aff_map[k] for k in keys if k in aff_map]
        if name and affs:
            pairs.append((name, affs, None))
    return _apply_aff_map(authors, pairs)


def _enrich_atlantis_press(soup, authors):
    """Atlantis Press: div.src-components-detailAffiliations."""
    aff_map = {}
    corr_sym = None
    for row in soup.select("div.src-components-detailAffiliations"):
        lbl = row.select_one("sup.src-components-detailAffiliationsLabel")
        desc = row.select_one("span.src-components-detailAffiliationsDesc")
        if desc is None:
            continue
        k = _clean(lbl.get_text()) if lbl is not None else ""
        txt = _clean(desc.get_text(" ", strip=True))
        if not txt:
            continue
        if re.match(r"^Corresponding\s+author", txt, re.I):
            corr_sym = k or "*"
            continue
        if k.isdigit():
            aff_map[k] = txt
    if not aff_map:
        return False
    # If only 1 affiliation, assign to all authors; otherwise match by author superscripts
    if len(aff_map) == 1:
        only = next(iter(aff_map.values()))
        for a in authors:
            if not a["affiliations"]:
                a["affiliations"] = [{"name": only}]
        return True
    pairs = []
    for el in soup.select('[class*="detailAuthor"]'):
        txt = _clean(el.get_text(" ", strip=True))
        sups = [s.get_text() for s in el.find_all("sup")]
        if not sups:
            continue
        sup_str = " ".join(sups)
        keys = _parse_sup_nums(sup_str)
        name = txt
        for s in sups:
            name = name.replace(s, " ")
        name = _clean(name).strip(" ,;*†")
        affs = [aff_map[k] for k in keys if k in aff_map]
        is_corr = bool(corr_sym and corr_sym in sup_str)
        if name and (affs or is_corr):
            pairs.append((name, affs, True if is_corr else None))
    return _apply_aff_map(authors, pairs)


def _enrich_sciendo(soup, authors):
    """Sciendo / Exeley React author popups: div.popup-container with h4 + div.fw-500 span.d-block."""
    pairs = []
    for box in soup.select("div.popup-container"):
        h4 = box.find("h4")
        fw = box.select_one("div.fw-500")
        if h4 is None or fw is None:
            continue
        name = _clean(h4.get_text(" ", strip=True))
        parts = [_clean(sp.get_text(" ", strip=True)) for sp in fw.select("span.d-block")]
        parts = [p for p in parts if p]
        aff = ", ".join(parts) if parts else _clean(fw.get_text(" ", strip=True))
        if name and aff:
            pairs.append((name, [aff], None))
    return _apply_aff_map(authors, pairs)


def _enrich_ojs_author_affilitation(soup, authors):
    """OJS custom theme: div.author > ... + div.article-author-affilitation."""
    pairs = []
    for box in soup.select("div.author"):
        aff_el = box.select_one("div.article-author-affilitation")
        if aff_el is None:
            continue
        aff = _clean(aff_el.get_text(" ", strip=True))
        name_el = box.find(["a", "strong", "span"])
        name = _clean(name_el.get_text(" ", strip=True)) if name_el else ""
        if name and aff:
            pairs.append((name, [aff], None))
    return _apply_aff_map(authors, pairs)


def _enrich_drupal_affiliation(soup, authors):
    """Drupal journal templates: field--name-field-affiliation or field-name-field-affilationnew."""
    # Variant 1: numbered authors + numbered affiliations (field-name-field-author-namesnew + field-name-field-affilationnew)
    auth_fld = soup.select_one("div.field-name-field-author-namesnew")
    aff_fld = soup.select_one("div.field-name-field-affilationnew")
    if auth_fld is not None and aff_fld is not None:
        aff_map = _split_numbered_sup_block(aff_fld)
        if aff_map:
            pairs = []
            # Walk text + sup inside auth_fld
            h = auth_fld.find(["h3", "h4", "p", "div"]) or auth_fld
            buf = ""
            cur_name = None
            for node in h.descendants:
                if getattr(node, "name", None) == "sup":
                    tok = _clean(node.get_text())
                    keys = _parse_sup_nums(tok)
                    is_corr = "*" in tok
                    cand = _clean(buf).strip(" ,;")
                    if cand:
                        cur_name = re.sub(r"^(?:and|&)\s+", "", cand, flags=re.I).strip(" ,;")
                        buf = ""
                    if cur_name:
                        affs = [aff_map[k] for k in keys if k in aff_map]
                        pairs.append((cur_name, affs, True if is_corr else None))
                        cur_name = None
                elif isinstance(node, str) and node.parent and node.parent.name != "sup":
                    buf += node
            if _apply_aff_map(authors, pairs):
                return True

    # Variant 2: single shared field--name-field-affiliation (no numbered markers)
    fld = soup.select_one("div.field--name-field-affiliation")
    if fld is not None:
        aff_map = _split_numbered_sup_block(fld)
        if not aff_map:
            txt = _clean(fld.get_text(" ", strip=True))
            if txt and len(txt) < 350:
                for a in authors:
                    if not a["affiliations"]:
                        a["affiliations"] = [{"name": txt}]
                return True
    return False


def _enrich_cdc_eid(soup, authors):
    """CDC Emerging Infectious Diseases: div#authors + div#author-affiliations span.affiliation."""
    auth_div = soup.find("div", id="authors")
    aff_div = soup.find("div", id="author-affiliations")
    if auth_div is None or aff_div is None:
        return False
    sym_map = {}
    for sp in aff_div.select("span.affiliation"):
        txt = _clean(sp.get_text(" ", strip=True))
        if not txt:
            continue
        if txt[0] in "*†‡§¶#":
            sym_map[txt[0]] = txt[1:].strip()
    if not sym_map:
        return False
    raw_auth = _clean(auth_div.get_text(" ", strip=True))
    pairs = []
    for part in re.split(r",\s*(?:and\s+)?|\s+and\s+", raw_auth):
        part = part.strip()
        if not part:
            continue
        syms = [ch for ch in part if ch in sym_map]
        name = re.sub(r"[*†‡§¶#]+", "", part).strip(" ,;")
        affs = [sym_map[s] for s in syms if s in sym_map]
        if name and affs:
            pairs.append((name, affs, None))
    return _apply_aff_map(authors, pairs)


def _enrich_asee_peer(soup, authors):
    """ASEE PEER: h4.panel-title containing 'Author Name <i>Institution</i>'."""
    pairs = []
    for h4 in soup.select("div.panel-heading h4.panel-title"):
        it = h4.find("i")
        if it is None:
            continue
        aff = _clean(it.get_text(" ", strip=True))
        # Name is the text node(s) before <i>
        name_parts = []
        for ch in h4.contents:
            if ch is it:
                break
            t = ch.get_text(" ", strip=True) if hasattr(ch, "get_text") else str(ch)
            if t.strip():
                name_parts.append(t.strip())
        name = _clean(" ".join(name_parts))
        if name and aff:
            pairs.append((name, [aff], None))
    return _apply_aff_map(authors, pairs)


def _enrich_elementor_institute_info(soup, authors):
    """WordPress/Elementor div.institute-info with <sup>1</sup>Affiliation."""
    box = soup.select_one("div.institute-info")
    if box is None:
        return False
    aff_map = _split_numbered_sup_block(box)
    if len(aff_map) == 1:
        only = next(iter(aff_map.values()))
        for a in authors:
            if not a["affiliations"]:
                a["affiliations"] = [{"name": only}]
        return True
    return False


def _enrich_bioscientifica_affiliates(soup, authors):
    """Bioscientifica / Endocrine Abstracts: div#authorAffiliates with <sup>1</sup>...; <sup>2</sup>..."""
    box = soup.find("div", id="authorAffiliates")
    if box is None:
        return False
    aff_map = _split_numbered_sup_block(box)
    if not aff_map:
        return False
    if len(aff_map) == 1:
        only = next(iter(aff_map.values()))
        for a in authors:
            if not a["affiliations"]:
                a["affiliations"] = [{"name": only}]
        return True
    # Match authors by links/spans preceding box with <sup>
    pairs = []
    parent = box.find_parent(["div", "section", "article"]) or soup
    for a_el in parent.select("a"):
        sib = a_el.find_next_sibling("sup")
        if sib is not None:
            name = _clean(a_el.get_text(" ", strip=True))
            keys = _parse_sup_nums(sib.get_text())
            affs = [aff_map[k] for k in keys if k in aff_map]
            if name and affs:
                pairs.append((name, affs, None))
    return _apply_aff_map(authors, pairs)


def _enrich_muse_aff_block(soup, authors):
    """Project MUSE review/article footer: div.aff-block > div.aff-entry > (div.aff-name, div.aff-text)."""
    pairs = []
    for entry in soup.select("div.aff-block div.aff-entry"):
        nm_el = entry.select_one("div.aff-name")
        tx_el = entry.select_one("div.aff-text")
        if nm_el is None or tx_el is None:
            continue
        nm = re.sub(r",?\s+(?:Jr|Sr|II|III|IV)\.?$", "", _clean(nm_el.get_text(" ", strip=True)), flags=re.I).strip()
        aff = _clean(tx_el.get_text(" ", strip=True))
        if nm and aff:
            pairs.append((nm, [aff], None))
    return _apply_aff_map(authors, pairs)


def _enrich_jstage_accordion(soup, authors):
    """J-STAGE accordion Author Information: 'Author's Organization：...' or '著者所属：...'."""
    for body in soup.select("div.accordion_body"):
        txt = _clean(body.get_text(" ", strip=True))
        m = re.search(r"(?:Author's Organization|著者所属)[：:]\s*(.+)", txt)
        if not m:
            continue
        aff = m.group(1).strip(" ;,.")
        # Trim trailing metadata if any
        aff = re.split(r"\s+(?:Published|発行日|Received|受付日|Copyright)[：:]", aff, maxsplit=1)[0].strip()
        if aff and len(aff) <= 250:
            for a in authors:
                if not a["affiliations"]:
                    a["affiliations"] = [{"name": aff}]
            return True
    return False


def _enrich_lww_info_holder(soup, authors):
    """LWW div.ejp-article-authors-info-holder: symbol-marked <p> lines or 'From the <sup>*</sup>...'."""
    holder = soup.select_one("div.ejp-article-authors-info-holder")
    if holder is None:
        return False
    sym_map = {}
    multi_affs = []
    for p in holder.find_all("p", recursive=False):
        txt = _clean(p.get_text(" ", strip=True))
        if not txt:
            continue
        if re.match(r"^(?:Received|Accepted|Disclosure|Supported|Copyright|This is an open-access|Address correspondence|Reprints|Corresponding)", txt, re.I):
            continue
        # Case 1: Leading symbol (†, ‡, *, §) at start of paragraph
        m_sym = re.match(r"^([†‡*§¶#])\s*(.+)", txt)
        if m_sym:
            sym, rest = m_sym.group(1), m_sym.group(2).strip()
            if rest and len(rest) >= 8:
                sym_map[sym] = rest
            continue
        # Case 2: "From the <sup>*</sup>Aff1, <sup>†</sup>Aff2, and <sup>‡</sup>Aff3."
        if re.match(r"^From\s+the\b", txt, re.I) and p.find("sup") is not None:
            parts = []
            cur = []
            started = False
            for node in p.descendants:
                if getattr(node, "name", None) == "sup":
                    if started and cur:
                        s = _clean(" ".join(cur)).strip(" ,;.")
                        s = re.sub(r",?\s+and$", "", s, flags=re.I).strip(" ,;.")
                        if s:
                            parts.append(s)
                        cur = []
                    started = True
                elif isinstance(node, str) and node.parent and node.parent.name != "sup" and started:
                    t = _clean(node)
                    if t:
                        cur.append(t)
            if started and cur:
                s = _clean(" ".join(cur)).strip(" ,;")
                if s:
                    parts.append(s)
            if parts:
                multi_affs = parts
                break

    if sym_map:
        matched = False
        for a in authors:
            nm = a.get("name") or ""
            found_syms = [s for s in sym_map if s in nm]
            if found_syms:
                a["affiliations"] = [{"name": sym_map[s]} for s in found_syms]
                matched = True
        if matched:
            return True

    if multi_affs:
        for a in authors:
            if not a["affiliations"]:
                a["affiliations"] = [{"name": x} for x in multi_affs]
        return True
    return False


def _enrich_ojs_author_affiliation_exact(soup, authors):
    """OJS / Spanish ministry template: <strong>Author</strong> <div class="article-author-affiliation">Aff</div>."""
    pairs = []
    for aff_div in soup.select("div.article-author-affiliation"):
        aff = _clean(aff_div.get_text(" ", strip=True))
        if not aff:
            continue
        parent = aff_div.parent
        nm_el = parent.find(["strong", "span", "a", "h4", "h5"]) if parent else None
        nm = _clean(nm_el.get_text(" ", strip=True)) if nm_el else ""
        if nm and nm != aff:
            pairs.append((nm, [aff], None))
    return _apply_aff_map(authors, pairs)


def _enrich_eprints_institute(soup, authors):
    """EPrints meta name='eprints.contributors_institute1_name' when only institution metadata is present."""
    insts = []
    for meta in soup.find_all("meta", attrs={"name": re.compile(r"^eprints\.contributors_institute\d*_name$", re.I)}):
        val = _clean(meta.get("content") or "")
        if val and val not in insts:
            insts.append(val)
    if insts and len(authors) == 1:
        authors[0]["affiliations"] = [{"name": x} for x in insts]
        return True
    return False


def _enrich_chalmers_orgname(soup, authors):
    """Chalmers / Pure repository: <p class="organizationName">Org</p>."""
    orgs = []
    for p in soup.select("p.organizationName"):
        txt = _clean(p.get_text(" ", strip=True))
        if txt and txt not in orgs:
            orgs.append(txt)
    if orgs:
        for a in authors:
            if not a["affiliations"]:
                a["affiliations"] = [{"name": o} for o in orgs]
        return True
    return False


def _enrich_spandidos_aff_bold(soup, authors):
    """Spandidos / similar: <span class="bold">Affiliations: </span><span>...</span>."""
    for sp in soup.select("span.bold"):
        if _clean(sp.get_text(" ", strip=True)).lower() == "affiliations:":
            nxt = sp.find_next_sibling("span")
            if nxt is not None:
                aff = _clean(nxt.get_text(" ", strip=True))
                if aff and len(aff) >= 8:
                    for a in authors:
                        if not a["affiliations"]:
                            a["affiliations"] = [{"name": aff}]
                    return True
    return False


def _enrich_marszalek_inst_field(soup, authors):
    """Marszalek / Drupal institutionField: <div class="... institutionField">...<span class="field-value">Org</span>."""
    orgs = []
    for box in soup.select("div.institutionField"):
        val = box.select_one("span.field-value")
        txt = _clean(val.get_text(" ", strip=True)) if val else ""
        if txt and txt not in orgs:
            orgs.append(txt)
    if orgs:
        for a in authors:
            if not a["affiliations"]:
                a["affiliations"] = [{"name": o} for o in orgs]
        return True
    return False


def _enrich_jaxa_th_aff(soup, authors):
    """Japanese repository table: <th>著者所属</th><td>Org</td>."""
    for th in soup.find_all("th"):
        if "著者所属" in _clean(th.get_text(" ", strip=True)):
            td = th.find_next_sibling("td")
            txt = _clean(td.get_text(" ", strip=True)) if td else ""
            if txt:
                for a in authors:
                    if not a["affiliations"]:
                        a["affiliations"] = [{"name": txt}]
                return True
    return False


def _enrich_healio_from_the(soup, authors):
    """Healio / SLACK journals: <hr class="section__separator"><div class="section__body"><p>From the ...</p>."""
    for div in soup.select("div.section__body"):
        p = div.find("p")
        if p is None:
            continue
        txt = _clean(p.get_text(" ", strip=True))
        m = re.match(r"^From\s+the\s+(.+?)(?:\.\s*(?:The authors|Funding|Disclosure|Address correspondence|Correspondence)|$)", txt, re.I)
        if m:
            aff = m.group(1).strip(" .;")
            # If the sentence contains author-initial parentheticals "(RS, DK)", skip splitting complexity if multiple orgs
            if aff and len(aff) >= 10:
                # Strip trailing parenthetical initial list if single institution
                aff_clean = re.sub(r"\s*\([A-Z]{1,4}(?:,\s*[A-Z]{1,4})*\)\s*$", "", aff).strip(" .;")
                if aff_clean and "(" not in aff_clean:
                    for a in authors:
                        if not a["affiliations"]:
                            a["affiliations"] = [{"name": aff_clean}]
                    return True
    return False


_AFF_ORG_HINT_RE = re.compile(
    r"\b(?:University|Univeristy|Universidad|Universit|Hospital|Department|Institute|College|School|"
    r"Center|Centre|Faculty|Clinic|Medical|Laboratory|Academy|Research|Polytechnic|Ministry)\b",
    re.I,
)


def _enrich_numbered_sup_p_aff(soup, authors):
    """Generic numbered <p><sup>1</sup>Institution...</p> matched against author superscripts in the page."""
    aff_map = {}
    aff_els = []
    seen_p = set()
    for sup in soup.find_all("sup"):
        p = sup.parent
        if p is None or p.name not in ("p", "div") or id(p) in seen_p:
            continue
        seen_p.add(id(p))
        num = _clean(sup.get_text())
        if not re.fullmatch(r"\d{1,2}", num):
            continue
        # Ensure it's a leaf affiliation paragraph (no nested block children)
        if p.find(["p", "div", "table", "ul", "ol"]):
            continue
        txt = _clean(" ".join(s for s in p.strings if s.parent is not sup)).strip(" ,;")
        if 15 <= len(txt) <= 350 and _AFF_ORG_HINT_RE.search(txt):
            if num not in aff_map:
                aff_map[num] = txt
                aff_els.append(p)
    if not aff_map or "1" not in aff_map:
        return False
    # Single affiliation: assign to all authors
    if len(aff_map) == 1:
        only = aff_map["1"]
        for a in authors:
            if not a["affiliations"]:
                a["affiliations"] = [{"name": only}]
        return True
    # Multiple affiliations: find author superscripts in elements near the affiliation block
    parent = aff_els[0].parent
    search_root = parent.parent if parent and parent.parent else (parent or soup)
    # Collect text with inline <sup> markers inside search_root (excluding aff_els themselves)
    author_sup_map = {}
    for el in search_root.find_all(["p", "div", "span", "strong", "li", "a"]):
        if el in aff_els or any(el in ae.descendants for ae in aff_els):
            continue
        if el.find("sup") is None:
            continue
        txt = _clean(el.get_text(" ", strip=True))
        if len(txt) > 800:
            continue
        # Match each author's surname followed closely by digits from <sup>
        for a in authors:
            nm = a.get("name") or ""
            toks = [t for t in re.split(r"[\s,.-]+", nm) if len(t) >= 3]
            if not toks:
                continue
            last_tok = toks[-1]
            # Look for last_tok followed by up to 20 chars then <sup>...</sup>
            m_pos = re.search(re.escape(last_tok) + r"[^a-zA-ZÀ-ÿ\u0400-\u04ff]{0,8}(\d+(?:\s*,\s*\d+)*)", txt, re.I)
            if m_pos:
                nums = re.findall(r"\d+", m_pos.group(1))
                valid = [n for n in nums if n in aff_map]
                if valid and nm not in author_sup_map:
                    author_sup_map[nm] = valid
    if not author_sup_map:
        return False
    matched = False
    for a in authors:
        nums = author_sup_map.get(a.get("name") or "")
        if nums and not a["affiliations"]:
            a["affiliations"] = [{"name": aff_map[n]} for n in nums]
            matched = True
    return matched


def enrich_template_affiliations(soup, lp_content, authors):
    """Fill affiliations (and explicit corresponding flags) for authors that currently have none."""
    if not authors or any(aff.get("name", "").strip() for a in authors for aff in (a.get("affiliations") or [])):
        return False

    if _has(lp_content, "aff-block") and _has(lp_content, "aff-entry") and _enrich_muse_aff_block(soup, authors):
        return True
    if _has(lp_content, "jstage.jst.go.jp") and (_has(lp_content, "Author's Organization") or _has(lp_content, "著者所属")) and _enrich_jstage_accordion(soup, authors):
        return True
    if _has(lp_content, "ejp-article-authors-info-holder") and _enrich_lww_info_holder(soup, authors):
        return True
    if _has(lp_content, "article-author-affiliation") and _enrich_ojs_author_affiliation_exact(soup, authors):
        return True
    if _has(lp_content, "eprints.contributors_institute") and _enrich_eprints_institute(soup, authors):
        return True
    if _has(lp_content, "organizationName") and _enrich_chalmers_orgname(soup, authors):
        return True
    if _has(lp_content, "Affiliations:") and _has(lp_content, 'class="bold"') and _enrich_spandidos_aff_bold(soup, authors):
        return True
    if _has(lp_content, "institutionField") and _enrich_marszalek_inst_field(soup, authors):
        return True
    if _has(lp_content, "著者所属") and _has(lp_content, "<th") and _enrich_jaxa_th_aff(soup, authors):
        return True
    if _has(lp_content, "section__separator") and _has(lp_content, "From the ") and _enrich_healio_from_the(soup, authors):
        return True
    if _has(lp_content, "contributor-details-pop-up") and _enrich_pubfactory(soup, authors):
        return True
    if _has(lp_content, "accordion-tabbed__tab-mobile") and (_has(lp_content, 'name="af') or _has(lp_content, 'name="AF')) and _enrich_atypon_anchored(soup, authors):
        return True
    if _has(lp_content, "authorLayer") and _enrich_atypon_author_layer(soup, authors):
        return True
    if _has(lp_content, "expandable-affiliations") and _has(lp_content, "NLM_aff") and _enrich_atypon_expandable_nlm(soup, authors):
        return True
    if _has(lp_content, "modal__body") and _has(lp_content, "Affiliations:") and _enrich_atypon_modal_single(soup, authors):
        return True
    if _has(lp_content, "fulltext affiliation") and _has(lp_content, "All authors:") and _enrich_fulltext_all_authors_aff(soup, authors):
        return True
    if _has(lp_content, "data-bs-content") and _has(lp_content, "data-bs-title") and _enrich_bootstrap_popover_authors(soup, authors):
        return True
    if _has(lp_content, "profile-link") and (_has(lp_content, "class='affil'") or _has(lp_content, 'class="affil"')) and _enrich_philpapers(soup, authors):
        return True
    if _has(lp_content, 'id="instituciones"') and _enrich_iated(soup, authors):
        return True
    if _has(lp_content, "labelArticleAuthors") and _enrich_doiserbia(soup, authors):
        return True
    if (_has(lp_content, "author-list__author") or _has(lp_content, "institution_list")) and _enrich_elife(soup, authors):
        return True
    if _has(lp_content, "dAffiliations") and _enrich_termedia(soup, authors):
        return True
    if _has(lp_content, "src-components-detailAffiliations") and _enrich_atlantis_press(soup, authors):
        return True
    if _has(lp_content, "popup-container") and _has(lp_content, "fw-500") and _enrich_sciendo(soup, authors):
        return True
    if _has(lp_content, "article-author-affilitation") and _enrich_ojs_author_affilitation(soup, authors):
        return True
    if (_has(lp_content, "field-name-field-affilationnew") or _has(lp_content, "field--name-field-affiliation")) and _enrich_drupal_affiliation(soup, authors):
        return True
    if _has(lp_content, 'id="author-affiliations"') and _has(lp_content, 'id="authors"') and _enrich_cdc_eid(soup, authors):
        return True
    if _has(lp_content, "authorship_") and _has(lp_content, "panel-title") and _enrich_asee_peer(soup, authors):
        return True
    if _has(lp_content, "institute-info") and _enrich_elementor_institute_info(soup, authors):
        return True
    if _has(lp_content, 'id="authorAffiliates"') and _enrich_bioscientifica_affiliates(soup, authors):
        return True
    if (
        _has(lp_content, "<sup>1</sup>")
        and not _has(lp_content, "fullTextBody")
        and not _has(lp_content, 'class="citation_author"')
        and _enrich_numbered_sup_p_aff(soup, authors)
    ):
        return True

    return False

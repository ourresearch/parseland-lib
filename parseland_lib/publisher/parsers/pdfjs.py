"""PDF.js viewer rendered scholarly PDFs (e.g. Firefox's built-in viewer).

Detects standalone Firefox PDF.js HTML pages (``resource://pdf.js/`` in
``<head>`` with no bibliographic ``citation_*`` / ``dc.creator`` meta tags)
and reads page 1 (and page 2 when page 1 is a title/cover page) from
``div.page > div.textLayer`` spans using typography (``top``, ``left``,
``font-size``) and standard scholarly layout conventions.
"""
import re
import unicodedata

from parseland_lib.publisher.parsers.parser import PublisherParser

_TOP_RE = re.compile(r"top:\s*(?:calc\(var\(--scale-factor\)\*([0-9.]+)px\)|([0-9.]+)%)")
_LEFT_RE = re.compile(r"left:\s*(?:calc\(var\(--scale-factor\)\*([0-9.]+)px\)|([0-9.]+)%)")
_FS_RE = re.compile(r"font-size:\s*calc\(var\(--scale-factor\)\*([0-9.]+)px\)")

_ARXIV_STAMP_RE = re.compile(r"^arXiv:\d{4}\.\d+", re.I)
_RUNNING_HEADER_RE = re.compile(
    r"^(?:Published as a conference paper|Date of publication|Digital Object Identi|"
    r"Version\s+[A-Z][a-z]+\s+\d|Preprint typeset using|Received\b|Accepted\b)",
    re.I,
)
_ABSTRACT_HEAD_RE = re.compile(r"^(?:A\s*B\s*S\s*T\s*R\s*A\s*C\s*T|Abstract|Summary)\b[:.\s]*(.*)$", re.I)
_ABSTRACT_STOP_RE = re.compile(
    r"^(?:Keywords?|Key\s+words?|Index\s+Terms?|PACS|MSC|Subject\s+headings?|"
    r"Preprint\s+submitted\s+to|1\.?\s+I\s*NTRODUCTION|I\.?\s+I\s*NTRODUCTION|"
    r"1\.?\s+Introduction|I\.?\s+Introduction)\b",
    re.I,
)
_SECTION_NUM_RE = re.compile(r"^(?:1\.?|I\.?)\s+[A-Z][A-Za-z\s-]{2,}$")
_DATE_LINE_RE = re.compile(
    r"^(?:\(?\s*Dated\s*:|\d{1,2}\s+(?:January|February|March|April|May|June|July|August|"
    r"September|October|November|December)\s+\d{4}|(?:January|February|March|April|May|June|"
    r"July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}|Version\s+)",
    re.I,
)
_AFFIL_KEYWORD_RE = re.compile(
    r"\b(?:University|Universit[äaéè]t|Universit[ée]|Universidad|Universidade|Department|Dept\.?|"
    r"Institute|Institut|Laboratory|Lab\b|Faculty|Faculdade|School|Center|Centre|College|"
    r"Academy|Technology|Technologies|Research|Hospital|Clinic|CNRS|Inria|INRIA|Meta\s+AI|"
    r"Google|Microsoft|IBM|Street|Road|Weg|Strasse|Straße|China|USA|UK|Germany|France|Spain|"
    r"Portugal|Poland|Japan|Australia|Canada|Singapore|Switzerland|Netherlands|Ukraine|Zealand|"
    r"Kingdom|Wuerzburg|Würzburg|Kyiv|Kiev|Beijing|Shanghai|Ningbo|Warsaw|Lisboa|Barcelona)\b",
    re.I,
)
_SUP_KEY_RE = re.compile(r"^[0-9a-zA-Z,;\s*∗†‡§¶#]+$")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}")
_IEEE_CRED_RE = re.compile(r"\((?:Fellow|Senior\s+Member|Member|Student\s+Member|Life\s+Fellow),?\s*IEEE\)", re.I)
_CORR_NAME_RE = re.compile(r"Corresponding\s+authors?\s*:\s*([^(\n@]+?)(?:\s*\(|$)", re.I)
_CORR_EMAIL_RE = re.compile(r"(?:Corresponding\s+authors?|Address\s+correspondence\s+to)\s*:\s*([^\s,;)]+@[^\s,;)]+)", re.I)
_SYM_KEYS = set("*∗†‡§¶")


def _norm_alpha(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "", s)


def _extract_spans(page_div):
    """Extract leaf text spans from a PDF.js div.page > div.textLayer."""
    tl = page_div.find("div", class_="textLayer") if page_div else None
    if tl is None:
        return []
    spans = []
    for sp in tl.find_all("span"):
        if sp.find("span") is not None:
            continue
        text = sp.get_text()
        if not text or not text.strip():
            continue
        st = sp.get("style") or ""
        # Fall back to parent span style when inner span only carries font-size.
        parent_st = (sp.parent.get("style") or "") if getattr(sp.parent, "name", None) == "span" else ""
        m_top = _TOP_RE.search(st) or _TOP_RE.search(parent_st)
        m_left = _LEFT_RE.search(st) or _LEFT_RE.search(parent_st)
        m_fs = _FS_RE.search(st) or _FS_RE.search(parent_st)
        if m_top:
            top = float(m_top.group(2)) if m_top.group(2) is not None else float(m_top.group(1)) / 7.92
        else:
            top = -1.0
        if m_left:
            left = float(m_left.group(2)) if m_left.group(2) is not None else float(m_left.group(1)) / 6.12
        else:
            left = -1.0
        fs = float(m_fs.group(1)) if m_fs else -1.0
        if _ARXIV_STAMP_RE.match(text.strip()):
            continue
        spans.append({"top": top, "left": left, "fs": fs, "text": text})
    return spans


def _join_span_text(prev, nxt):
    """Join two spans on the same visual line with smart spacing."""
    if not prev:
        return nxt
    if not nxt:
        return prev
    if prev.endswith(("´", "`", "^", "¨", "-", "/", "(", "[", "“", "‘")):
        return prev + nxt
    if nxt.startswith((",", ".", ":", ";", ")", "]", "”", "’", "-", "?", "!")):
        return prev + nxt
    # Small-caps split: single uppercase letter followed by uppercase continuation (e.g. "A" + "BSTRACT", "S" + "EMI")
    if len(prev.split()[-1]) <= 2 and prev[-1].isupper() and nxt[0].isupper() and nxt.isupper():
        return prev + nxt
    # Drop-cap or split single initial letter ("I" + "n the framework")
    if len(prev) == 1 and prev.isupper() and nxt[0].islower():
        return prev + nxt
    return prev + " " + nxt


def _group_visual_lines(spans):
    """Group spans into visual lines, preserving per-line spans and coordinates."""
    lines = []
    for sp in spans:
        t = sp["text"].strip()
        if not t:
            continue
        top, left, fs = sp["top"], sp["left"], sp["fs"]
        same_line = False
        if lines and top >= 0 and lines[-1]["top"] >= 0:
            if abs(top - lines[-1]["top"]) < 0.7 and (
                left >= lines[-1]["last_left"] - 0.5 or abs(top - lines[-1]["top"]) < 0.15
            ):
                same_line = True
        if same_line:
            lines[-1]["text"] = _join_span_text(lines[-1]["text"], t)
            lines[-1]["last_left"] = left
            lines[-1]["max_fs"] = max(lines[-1]["max_fs"], fs)
            lines[-1]["spans"].append(sp)
        else:
            lines.append({
                "top": top,
                "left": left,
                "last_left": left,
                "fs": fs,
                "max_fs": fs,
                "text": t,
                "spans": [sp],
            })
    return lines


def _parse_sup_keys(raw):
    """Parse a superscript marker string like '1,2,*' or '12' or '∗' into key tokens."""
    s = raw.strip()
    if not s:
        return []
    keys = []
    # Extract symbols first
    for ch in s:
        if ch in _SYM_KEYS:
            keys.append("*" if ch == "∗" else ch)
    # Extract numbers (comma/space separated, or if two single-digit keys glued like '12' when >10?)
    nums = re.findall(r"\d+", s)
    for n in nums:
        keys.append(n)
    return keys


def _is_sup_span(sp, base_fs):
    """True when a span is visually a superscript relative to base_fs."""
    if base_fs <= 0 or sp["fs"] <= 0:
        return False
    if sp["fs"] > base_fs * 0.82:
        return False
    t = sp["text"].strip()
    return bool(t and len(t) <= 10 and _SUP_KEY_RE.match(t))


def _clean_author_name(name):
    name = _IEEE_CRED_RE.sub("", name)
    name = re.sub(r"\s+", " ", name).strip(" ,;:*∗†‡§¶·•")
    # Strip trailing superscript digits glued to a name
    name = re.sub(r"(?<=[A-Za-z])[\d,]+$", "", name).strip(" ,;:")
    return name


def _looks_like_person_name(text):
    t = _clean_author_name(text)
    if not t or len(t) < 3 or len(t) > 65:
        return False
    if "@" in t or "http" in t.lower() or "doi" in t.lower():
        return False
    if _DATE_LINE_RE.match(t) or _AFFIL_KEYWORD_RE.search(t):
        return False
    words = t.split()
    if not (2 <= len(words) <= 6):
        return False
    if sum(1 for w in words if re.search(r"[A-Za-zÀ-ÖØ-öø-ÿ]", w)) < 2:
        return False
    return True


def _extract_abstract_from_lines(lines):
    """Extract abstract text from reconstructed PDF.js visual lines."""
    start_idx = None
    first_chunk = ""
    abs_left = -1.0
    for i, ln in enumerate(lines):
        m = _ABSTRACT_HEAD_RE.match(ln["text"].strip())
        if m:
            # Guard against body prose starting with "Abstract models..."
            rest = m.group(1).strip()
            if rest and len(ln["spans"]) == 1 and not ln["text"].startswith(("ABSTRACT", "Abstract:", "Abstract.")):
                continue
            start_idx = i
            first_chunk = rest
            abs_left = ln["left"]
            break
    if start_idx is None:
        return None

    parts = [first_chunk] if first_chunk else []
    prev_top = lines[start_idx]["top"]
    body_left = None
    body_fs = None

    for ln in lines[start_idx + 1:]:
        txt = ln["text"].strip()
        if not txt:
            continue
        top, left, fs = ln["top"], ln["left"], ln["max_fs"]
        if _ABSTRACT_STOP_RE.match(txt):
            break
        if prev_top >= 0 and top >= 0:
            # Column jump from left column back up to right column
            if body_left is not None and body_left < 42 and left > 47 and top < prev_top - 4.0:
                break
            # Standalone page number at bottom
            if top > 85 and txt.isdigit():
                break
            # Footnote block at bottom of page (smaller font or starts with symbol)
            if top > 74 and (
                (body_fs and fs > 0 and fs < body_fs * 0.88 and txt[0] in "*∗†‡§¶12345")
                or re.match(r"^[∗*†‡§¶]\s*(?:Corresponding|Equal|E-mail|Email|Supported|Department|University|School|Centre|Center|Mathematical)", txt, re.I)
            ):
                break
            # Numbered section heading after vertical gap
            if top - prev_top > 2.2 and _SECTION_NUM_RE.match(txt):
                break
        else:
            # Fallback for pages without top% coordinates
            if _SECTION_NUM_RE.match(txt) or (len(txt) <= 3 and txt.isdigit()):
                break

        if body_left is None and left >= 0:
            body_left = left
        if body_fs is None and fs > 0:
            body_fs = fs
        if top >= 0:
            prev_top = top
        parts.append(txt)

    if not parts:
        return None
    # Join lines, de-hyphenating soft line breaks when the next line starts lowercase
    out = parts[0]
    for p in parts[1:]:
        if out.endswith("-") and p and p[0].islower():
            out = out[:-1] + p
        else:
            out = out + " " + p
    out = re.sub(r"\s+", " ", out).strip()
    return out if len(out) >= 80 else None


def _parse_affiliations_map(lines, all_page1_lines):
    """Build {sup_key: affiliation_text} from affiliation lines (between authors and abstract, or page-1 footnotes)."""
    key_map = {}

    def _scan_region(region_lines, is_footnote=False):
        # Detect postfix-keyed affiliation blocks (e.g. "Univ. A 1; Univ. B 2; Univ. C 3.")
        # where the first non-empty line starts with text (not a superscript) and contains a
        # superscript followed by ';' or '.'.
        if not is_footnote and region_lines:
            first_spans = region_lines[0]["spans"]
            main0 = max((sp["fs"] for sp in first_spans if sp["fs"] > 0), default=0)
            if first_spans and not _is_sup_span(first_spans[0], main0) and any(
                _is_sup_span(sp, main0) and _parse_sup_keys(sp["text"])
                for sp in first_spans[1:]
            ) and ";" in region_lines[0]["text"]:
                all_spans = [
                    sp for ln in region_lines
                    if not _DATE_LINE_RE.match(ln["text"].strip())
                    and not _EMAIL_RE.search(ln["text"])
                    for sp in ln["spans"]
                ]
                has_postfix = any(
                    _is_sup_span(sp, main0) and _parse_sup_keys(sp["text"])
                    for sp in all_spans
                )
                if has_postfix:
                    buf = ""
                    found_any = False
                    for sp in all_spans:
                        t = sp["text"].strip()
                        if not t:
                            continue
                        if _is_sup_span(sp, main0):
                            ks = _parse_sup_keys(t)
                            val = re.sub(r"\s+", " ", buf).strip(" ,;.")
                            if ks and val and not _EMAIL_RE.fullmatch(val):
                                for k in ks:
                                    key_map.setdefault(k, val)
                                found_any = True
                            buf = ""
                        else:
                            t_clean = t.lstrip("; ") if not buf else t
                            if t_clean in (".", ";", ","):
                                continue
                            buf = _join_span_text(buf, t_clean)
                    if found_any:
                        return

        cur_keys = []
        cur_text = []

        def flush():
            nonlocal cur_keys, cur_text
            if cur_keys and cur_text:
                joined = re.sub(r"\s+", " ", " ".join(cur_text)).strip(" ,;")
                # Remove trailing "(e-mail: ...)"
                joined = re.sub(r"\s*\(e-?mail:[^)]+\)\.?", "", joined, flags=re.I).strip(" ,;")
                # Drop pure email / equal-contribution / corresponding / funding notes
                if joined and not _EMAIL_RE.fullmatch(joined) and not re.match(
                    r"^(?:Equal contribution|Corresponding author|Address correspondence|"
                    r"E-?mail|Supported by|This author|Work done|Preprint|Copyright)\b",
                    joined,
                    re.I,
                ):
                    for k in cur_keys:
                        if k not in key_map:
                            key_map[k] = joined
            cur_keys, cur_text = [], []

        for ln in region_lines:
            txt = ln["text"].strip()
            if not txt:
                continue
            if _DATE_LINE_RE.match(txt) or _EMAIL_RE.fullmatch(txt):
                flush()
                continue
            if re.match(r"^(?:Keywords?|Key\s+words?|Index\s+Terms?|Corresponding\s+author|Address\s+correspondence|Equal\s+contribution)\b", txt, re.I):
                flush()
                continue
            # Check if line has multiple inline superscript-keyed affiliations, e.g. "1 Waseda University, 2 Megvii Technology"
            spans = ln["spans"]
            main_fs = max((sp["fs"] for sp in spans if sp["fs"] > 0), default=0)
            inline_entries = []
            cur_sp_k = None
            cur_sp_parts = []
            for sp in spans:
                t = sp["text"].strip()
                if not t:
                    continue
                if _is_sup_span(sp, main_fs):
                    ks = _parse_sup_keys(t)
                    if ks:
                        if cur_sp_k is not None and cur_sp_parts:
                            inline_entries.append((cur_sp_k, " ".join(cur_sp_parts)))
                        cur_sp_k = ks
                        cur_sp_parts = []
                        continue
                if cur_sp_k is not None:
                    cur_sp_parts.append(t)
            if cur_sp_k is not None and cur_sp_parts:
                inline_entries.append((cur_sp_k, " ".join(cur_sp_parts)))

            if len(inline_entries) >= 2:
                flush()
                for ks, val in inline_entries:
                    val = re.sub(r"\s+", " ", val).strip(" ,;")
                    val = re.sub(r"\s*\(e-?mail:[^)]+\)\.?", "", val, flags=re.I).strip(" ,;")
                    if val and not _EMAIL_RE.fullmatch(val):
                        for k in ks:
                            key_map.setdefault(k, val)
                continue

            # Single keyed entry starting this line
            first_sp = spans[0]
            first_t = first_sp["text"].strip()
            starts_with_key = False
            if _is_sup_span(first_sp, main_fs) and _parse_sup_keys(first_t):
                starts_with_key = True
                ks = _parse_sup_keys(first_t)
                rest = " ".join(sp["text"].strip() for sp in spans[1:]).strip()
                # Also handle semicolons separating inline keyed entries? Handled below if needed
                flush()
                cur_keys = ks
                if rest:
                    cur_text = [rest]
            elif is_footnote and re.match(r"^([∗*†‡§¶]|\d{1,2})\s+(.+)", txt):
                m = re.match(r"^([∗*†‡§¶]|\d{1,2})\s+(.+)", txt)
                k = "*" if m.group(1) == "∗" else m.group(1)
                flush()
                cur_keys = [k]
                cur_text = [m.group(2).strip()]
            elif cur_keys:
                # Continuation line of previous affiliation (stop if email or funding sentence)
                if _EMAIL_RE.search(txt) and not _AFFIL_KEYWORD_RE.search(txt):
                    flush()
                elif re.match(r"^(?:Supported by|This author|Email|E-mail)", txt, re.I):
                    flush()
                else:
                    # Handle "1 Univ A; 2 Univ B" joined on a line
                    cur_text.append(txt)
        flush()

    _scan_region(lines, is_footnote=False)
    if not key_map:
        # Check bottom-of-page-1 footnotes
        fn_lines = [ln for ln in all_page1_lines if ln["top"] >= 70.0]
        _scan_region(fn_lines, is_footnote=True)
    return key_map


def _parse_header_authors_and_affiliations(lines):
    """Parse authors, affiliations, and corresponding marks from page-1 visual lines."""
    # Find where header ends (Abstract, Key Words, or dissertation declaration)
    header_end = len(lines)
    for i, ln in enumerate(lines):
        t = ln["text"].strip()
        if (
            _ABSTRACT_HEAD_RE.match(t)
            or re.match(r"^(?:Keywords?|Key\s+words?|Index\s+Terms?|A dissertation submitted)\b", t, re.I)
            or (ln["top"] > 74.0 and i > 4)
        ):
            header_end = i
            break
    header = [ln for ln in lines[:header_end] if not _RUNNING_HEADER_RE.match(ln["text"].strip())]
    if len(header) < 2:
        return []

    # Skip title lines at top of header
    # Determine title font size from the first few lines
    first_fs = header[0]["max_fs"]
    max_top_fs = max((ln["max_fs"] for ln in header[:4] if ln["max_fs"] > 0), default=first_fs)
    title_end = 1
    while title_end < len(header):
        ln = header[title_end]
        txt = ln["text"].strip()
        # Title continues if same large font size (within 8%), OR consecutive ALL-CAPS title line at top
        same_large_fs = (
            max_top_fs >= 13.0
            and ln["max_fs"] >= max_top_fs * 0.90
            and (header[title_end - 1]["top"] < 0 or ln["top"] - header[title_end - 1]["top"] < 3.8)
        )
        all_caps_title = (
            header[0]["text"].isupper()
            and txt.isupper()
            and len(txt) > 10
            and ln["top"] < 15.0
        )
        if same_large_fs or all_caps_title:
            title_end += 1
        else:
            break

    body = header[title_end:]
    if not body:
        return []

    # Case 1: Dissertation "by" line ("by" -> author name)
    if body[0]["text"].strip().lower() == "by" and len(body) >= 2:
        cand = _clean_author_name(body[1]["text"])
        if _looks_like_person_name(cand):
            return [{"name": cand, "affiliations": [], "is_corresponding": None}]

    # Case 2: Stacked author+affiliation+email cards (multiple email lines interleaved with names)
    email_indices = [i for i, ln in enumerate(body) if _EMAIL_RE.fullmatch(ln["text"].strip())]
    if len(email_indices) >= 2:
        # Check if lines before email blocks look like individual author cards
        cards = []
        start = 0
        for eidx in email_indices:
            chunk = [ln["text"].strip() for ln in body[start:eidx] if ln["text"].strip()]
            start = eidx + 1
            if chunk and _looks_like_person_name(chunk[0]):
                name = _clean_author_name(chunk[0])
                aff = ", ".join(chunk[1:]).strip(" ,")
                cards.append({
                    "name": name,
                    "affiliations": [aff] if aff else [],
                    "is_corresponding": None,
                })
        if len(cards) >= 2:
            return cards

    # Case 3: Standard academic byline (superscript-indexed or plain comma/and list)
    # Identify author lines vs affiliation lines
    author_fs = body[0]["max_fs"]
    author_lines = []
    affil_lines = []
    in_affils = False
    for ln in body:
        txt = ln["text"].strip()
        if not txt:
            continue
        if not in_affils:
            first_sp = ln["spans"][0]
            starts_sup_aff = (
                author_lines
                and _is_sup_span(first_sp, author_fs)
                and _parse_sup_keys(first_sp["text"])
                and len(ln["spans"]) >= 2
                and _AFFIL_KEYWORD_RE.search(txt)
            )
            starts_sup_only = (
                author_lines
                and _is_sup_span(first_sp, author_fs)
                and _parse_sup_keys(first_sp["text"])
                and not _looks_like_person_name(" ".join(sp["text"] for sp in ln["spans"][1:]))
            )
            is_smaller_block = (
                author_lines
                and author_fs > 0
                and 0 < ln["max_fs"] < author_fs * 0.85
            )
            is_address_line = (
                author_lines
                and re.search(r"\d", txt)
                and not any(_is_sup_span(sp, author_fs) for sp in ln["spans"])
            )
            if (
                starts_sup_aff
                or starts_sup_only
                or is_smaller_block
                or is_address_line
                or _DATE_LINE_RE.match(txt)
                or _EMAIL_RE.search(txt)
                or (author_lines and _AFFIL_KEYWORD_RE.search(txt))
                or (author_lines and re.match(r"^(?:Equal\s+contribution|Corresponding\s+author|Address\s+correspondence)\b", txt, re.I))
            ):
                in_affils = True
                affil_lines.append(ln)
            else:
                author_lines.append(ln)
        else:
            affil_lines.append(ln)

    if not author_lines:
        return []

    # Parse author spans from author_lines, preserving attached superscript keys
    parsed_authors = []  # list of (name, [keys])
    has_sups = any(
        _is_sup_span(sp, author_fs) and _parse_sup_keys(sp["text"])
        for ln in author_lines
        for sp in ln["spans"]
    )

    if has_sups:
        cur_name = ""
        cur_keys = []

        def flush_author():
            nonlocal cur_name, cur_keys
            # Handle multiple comma/and-separated names inside cur_name when no sups separated them
            cleaned_block = _IEEE_CRED_RE.sub("", cur_name).strip()
            parts = [
                _clean_author_name(p)
                for p in re.split(r"\s*,\s*|\s+and\s+", cleaned_block)
                if _clean_author_name(p)
            ]
            for idx, nm in enumerate(parts):
                ks = list(cur_keys) if idx == len(parts) - 1 else []
                parsed_authors.append([nm, ks])
            cur_name, cur_keys = "", []

        for ln in author_lines:
            for sp in ln["spans"]:
                t = sp["text"].strip()
                if not t:
                    continue
                if _is_sup_span(sp, author_fs):
                    ks = _parse_sup_keys(t)
                    if ks:
                        cur_keys.extend(ks)
                    continue
                # If we already collected superscript keys for the previous author, a new text span starts the next author
                # (unless it's just punctuation like "," or "(Fellow, IEEE),")
                if cur_keys:
                    t_stripped = _IEEE_CRED_RE.sub("", t).strip(" ,;")
                    t_stripped = re.sub(r"^and\s+", "", t_stripped, flags=re.I).strip()
                    flush_author()
                    if t_stripped:
                        cur_name = t_stripped
                else:
                    cur_name = _join_span_text(cur_name, t)
        flush_author()
    else:
        joined = " ".join(ln["text"].strip() for ln in author_lines)
        joined = _IEEE_CRED_RE.sub("", joined)
        for part in re.split(r"\s*,\s*|\s+and\s+", joined):
            nm = _clean_author_name(part)
            if nm:
                parsed_authors.append([nm, []])

    # Filter out obviously non-name artifacts
    parsed_authors = [(nm, ks) for nm, ks in parsed_authors if _looks_like_person_name(nm)]
    if not parsed_authors:
        return []

    # Map affiliations
    aff_map = _parse_affiliations_map(affil_lines, lines) if has_sups else {}
    shared_aff = None
    if not aff_map and affil_lines:
        # Collect contiguous non-date, non-email affiliation lines as shared affiliation
        shared_parts = []
        for ln in affil_lines:
            t = ln["text"].strip()
            if not t or _DATE_LINE_RE.match(t) or _EMAIL_RE.fullmatch(t):
                continue
            if re.match(r"^(?:Keywords?|Key\s+words?|Corresponding|Equal\s+contribution|Address\s+correspondence)\b", t, re.I):
                break
            shared_parts.append(t)
        if shared_parts:
            shared_aff = ", ".join(shared_parts)

    # Detect corresponding author(s)
    corr_keys = set()
    corr_names = []
    corr_emails = []
    full_p1_text = "\n".join(ln["text"] for ln in lines)
    for ln in lines:
        t = ln["text"].strip()
        if re.search(r"corresponding\s+author", t, re.I):
            if m := _CORR_EMAIL_RE.search(t):
                corr_emails.append(m.group(1).lower())
            elif m := _CORR_NAME_RE.search(t):
                cand = m.group(1).strip(" ,.;:")
                if cand and "@" not in cand:
                    corr_names.append(cand)
            if re.match(r"^[∗*]\s*Corresponding\s+author\b", t, re.I) or (
                ln["spans"] and ln["spans"][0]["text"].strip() in ("*", "∗") and "corresponding author" in t.lower()
            ):
                corr_keys.add("*")
        elif m := _CORR_EMAIL_RE.search(t):
            corr_emails.append(m.group(1).lower())
    # If "*" means "Equal contribution", do NOT treat "*" as corresponding
    if re.search(r"[∗*]\s*Equal\s+contribution", full_p1_text, re.I):
        corr_keys.discard("*")

    results = []
    any_corr = False
    for nm, ks in parsed_authors:
        affs = []
        if has_sups and aff_map:
            for k in ks:
                if k in aff_map and aff_map[k] not in affs:
                    affs.append(aff_map[k])
                elif len(k) == 2 and k.isdigit() and k not in aff_map:
                    # Glued single-digit keys like "12" -> "1", "2"
                    for d in k:
                        if d in aff_map and aff_map[d] not in affs:
                            affs.append(aff_map[d])
        elif shared_aff:
            affs = [shared_aff]

        is_corr = False
        if any(k in corr_keys for k in ks):
            is_corr = True
        nm_norm = _norm_alpha(nm)
        if not is_corr and corr_names:
            if any(_norm_alpha(cn) == nm_norm or nm_norm in _norm_alpha(cn) for cn in corr_names):
                is_corr = True
        if not is_corr and corr_emails:
            tokens = [tok for tok in re.split(r"[\s.-]+", nm) if len(_norm_alpha(tok)) >= 3]
            last = _norm_alpha(tokens[-1]) if tokens else ""
            if last and any(last in _norm_alpha(em.split("@", 1)[0]) for em in corr_emails):
                is_corr = True
        if is_corr:
            any_corr = True
        results.append({
            "name": nm,
            "affiliations": affs,
            "is_corresponding": True if is_corr else None,
        })

    if any_corr:
        for a in results:
            if a["is_corresponding"] is None:
                a["is_corresponding"] = False
    return results


class PdfJsPaper(PublisherParser):
    parser_name = "pdfjs_paper"

    def is_publisher_specific_parser(self):
        head = self.soup.head
        if head is None:
            return False
        has_pdfjs = any(
            "pdf.js/" in (tag.get("src") or tag.get("href") or "")
            for tag in head.find_all(("script", "link"), recursive=False)
        )
        if not has_pdfjs:
            return False
        # Do not override pages that already carry standard citation metadata
        if head.find("meta", attrs={"name": "citation_author"}):
            return False
        return True

    def authors_found(self):
        if not self.is_publisher_specific_parser():
            return False
        p1 = self.soup.find("div", class_="page", attrs={"data-page-number": "1"})
        return p1 is not None and p1.find("div", class_="textLayer") is not None

    def parse(self):
        p1 = self.soup.find("div", class_="page", attrs={"data-page-number": "1"})
        spans1 = _extract_spans(p1)
        lines1 = _group_visual_lines(spans1)
        authors = _parse_header_authors_and_affiliations(lines1)
        abstract = _extract_abstract_from_lines(lines1)
        if not abstract and len(lines1) <= 35:
            p2 = self.soup.find("div", class_="page", attrs={"data-page-number": "2"})
            if p2 is not None:
                lines2 = _group_visual_lines(_extract_spans(p2))
                abstract = _extract_abstract_from_lines(lines2)
        return {"authors": authors, "abstract": abstract}


def parse_epdf_details_panel(soup):
    """Read an Atypon/SPJ ePDF reader's Details panel (RDFa authors + abstract)
    and enrich authors with numbered affiliations and corresponding marks from
    the rendered first page's PDF.js text layer.
    """
    dp = soup.find("div", class_="details-panel")
    if dp is None:
        return {"authors": [], "abstract": None}

    author_names = []
    for el in dp.select('[property="author"]'):
        given = el.find(attrs={"property": "givenName"})
        family = el.find(attrs={"property": "familyName"})
        if given is not None or family is not None:
            parts = [
                " ".join(p.get_text(" ", strip=True).split())
                for p in (given, family)
                if p is not None
            ]
            name = " ".join(p for p in parts if p)
        else:
            name = " ".join(el.get_text(" ", strip=True).split())
        if name:
            author_names.append(name)

    abstract = None
    abs_el = dp.select_one("section.abstract")
    if abs_el is not None:
        paras = [
            " ".join(p.get_text(" ", strip=True).split())
            for p in abs_el.find_all(["p", "div"], attrs={"role": "paragraph"})
        ]
        if not paras:
            paras = [
                " ".join(p.get_text(" ", strip=True).split())
                for p in abs_el.find_all("p")
            ]
        if paras:
            abstract = " ".join(p for p in paras if p)
        else:
            txt = " ".join(abs_el.get_text(" ", strip=True).split())
            txt = re.sub(r"^Abstract\s*:?\s*", "", txt, flags=re.I)
            if txt:
                abstract = txt

    if not author_names:
        return {"authors": [], "abstract": abstract}

    # Try to enrich authors from page 1's rendered textLayer.
    tl = soup.select_one("div.page div.textLayer")
    author_keys = [[] for _ in author_names]
    author_corr = [False for _ in author_names]
    aff_map = {}
    has_corr_note = False

    if tl is not None:
        raw_spans = []
        for sp in tl.find_all("span"):
            if sp.find("span") is not None:
                continue
            t = sp.get_text().strip()
            if t:
                raw_spans.append(t)

        # Match each known author name in order within the top header spans.
        cursor = 0
        last_author_end = -1
        used_num_keys = set()
        for idx, nm in enumerate(author_names):
            nm_norm = _norm_alpha(nm)
            if not nm_norm:
                continue
            matched = -1
            search_limit = min(len(raw_spans), max(cursor + 30, 50))
            for j in range(cursor, search_limit):
                cand = re.sub(r"^(?:,|and\b|&)\s*", "", raw_spans[j], flags=re.I)
                cand = re.sub(r"^(?:,|and\b|&)\s*", "", cand, flags=re.I)
                if _norm_alpha(cand) == nm_norm:
                    matched = j
                    break
            if matched < 0:
                continue
            cursor = matched + 1
            last_author_end = matched + 1
            # Check immediately following span for superscript affiliation/corr markers.
            if matched + 1 < len(raw_spans):
                nxt = raw_spans[matched + 1]
                if len(nxt) <= 12 and _SUP_KEY_RE.match(nxt) and re.search(r"[\d*∗†‡§¶]", nxt):
                    keys = _parse_sup_keys(nxt)
                    for k in keys:
                        if k == "*":
                            author_corr[idx] = True
                        elif k.isdigit():
                            author_keys[idx].append(k)
                            used_num_keys.add(k)
                    cursor = matched + 2
                    last_author_end = matched + 2

        if last_author_end > 0 and used_num_keys:
            abs_prefix = _norm_alpha(abstract[:40]) if abstract else ""
            cur_key = None
            cur_parts = []
            for j in range(last_author_end, min(len(raw_spans), last_author_end + 80)):
                tok = raw_spans[j]
                if re.match(r"^[*∗]?\s*(?:Address\s+correspondence|Corresponding\s+author)", tok, re.I):
                    has_corr_note = True
                    break
                if re.match(r"^[†‡§¶]\s*(?:These\s+authors|Equal)", tok, re.I):
                    break
                if re.match(r"^(?:Abstract|Introduction|Keywords?)\b", tok, re.I):
                    break
                if abs_prefix and len(tok) >= 20 and abs_prefix.startswith(_norm_alpha(tok[:30])):
                    break
                if tok.isdigit() and tok in used_num_keys:
                    if cur_key is not None and cur_parts:
                        aff_map[cur_key] = " ".join(cur_parts)
                    cur_key = tok
                    cur_parts = []
                elif cur_key is not None:
                    if cur_parts and cur_parts[-1].endswith("-"):
                        cur_parts[-1] = cur_parts[-1][:-1] + tok
                    else:
                        cur_parts.append(tok)
            if cur_key is not None and cur_parts:
                aff_map[cur_key] = " ".join(cur_parts)

    any_corr = any(author_corr) and (has_corr_note or any(author_corr))
    authors = []
    for idx, nm in enumerate(author_names):
        affs = []
        for k in author_keys[idx]:
            if k in aff_map and aff_map[k] not in affs:
                affs.append(aff_map[k])
        authors.append({
            "name": nm,
            "affiliations": affs,
            "is_corresponding": author_corr[idx] if any_corr else None,
        })

    return {"authors": authors, "abstract": abstract}

from parseland_lib import soup_index as _sx
import re

from bs4 import NavigableString, Tag

from parseland_lib.publisher.parsers.parser import PublisherParser


# Korean society journal sites on the shared "article.php?code=" template (rjcc.or.kr, kosomes.or.kr, ksie.ne.kr,
# joie.or.kr, ... ~70 sites; oxjob #2268, template korean-article-php). The pages carry no citation_* meta tags; the
# byline is div.fulltext-wrap > #engInfo / #korInfo: div.ft-author (names, comma separated, each followed by
# superscript markers, a dagger or star, an empty mailto link, an ORCID link), div.ft-author-aff (one affiliation per
# <br>, led by a <sup> marker when there are several) and div.ft-author-cor / div.ft-author-note (the corresponding
# author note). The reference list is div.ft-reference > ol > li; acknowledgments are the JATS div.ack section.
# Titles after a name ("Kyunhee Cho, PT, Prof., PhD") are dropped like degrees; a mailto link inside the marker <sup>
# counts as the author's mail icon; a Korean affiliation line marked 교신저자 (corresponding author) marks the author
# holding its marker; and when the byline has no affiliation, the note "Corresponding Author : Kim, Minjun, <title>
# <address> Tel : ..." gives that author's, only when it names an institution and carries no phone, e-mail or URL.
# An affiliation line that is only a romanized name ("Lee, Sujoung") is dropped, and a phone number glued to the end
# of one ("Daejeon 34103, Korea042-866-3649") is cut. A mail icon marks its author only when the corresponding note
# gives no e-mail address or gives that author's.
_MARK = re.compile(r"[0-9]+|[A-Za-z]|\*+|†+|‡+|§+|¶+|#+")
_SYMBOLS = re.compile(r"[*†‡§¶#]+")
_DEGREE = re.compile(r"^(PT|OT|RN|MD|PhD|Ph\.?\s?D\.?|M\.?D\.?|MS|MSc|M\.?S\.?|BS|BSc|MA|MPH|DDS|DMD|DVM|PharmD|"
                     r"RPh|DrPH|MBA|CNS|APRN|NP|(?:Assoc(?:iate)?\.?\s*|Assist(?:ant)?\.?\s*|Asst\.?\s*)?"
                     r"Prof(?:essor)?\.?|Dr\.?)$", re.I)
_CORRESPONDING = re.compile(r"correspond|reprint|교신", re.I)
_EMAIL = re.compile(r"\s*[;,]?\s*(?:e-?mail|email)\s*[:：.]?\s*\S+@\S+", re.I)
_EMAIL_IN_PARENS = re.compile(r"\s*[(（][^()（）]*@[^()（）]*[)）]")
_COR_LEAD = re.compile(r"correspond\w*(?:\s+author)?\s*[:：]?\s*", re.I)
_CONTACT = re.compile(r"\s*[,;]?\s*\b(?:Tel|Phone|Fax|E-?\s?mail)\b\s*[:：.].*$", re.I)
_ROLE = re.compile(r"^(?:(?:Associate|Assistant|Senior|Chief|Principal|Research|Visiting|Adjunct|Emeritus|Clinical|"
                   r"Post-?doctoral|Graduate|Doctoral|Ph\.?\s?D\.?|Master'?s?)\s+)*(?:Professor|Fellow|Researcher|"
                   r"Lecturer|Scientist|Engineer|Student|Candidate|Director|Manager|Instructor|Scholar|Investigator)\b"
                   r"[\s,]*", re.I)
_NAME_LIKE = re.compile(r"^[A-Z][a-z]+,\s*[A-Z][a-z]+(?:-[A-Za-z][a-z]+)?$")  # "Lee, Sujoung": a name, not a place
_PHONE_TAIL = re.compile(r"\s*(?:\+\d{1,3}[-.\s]?)?\(?\d{2,4}\)?[-.\s]\d{3,4}[-.]\d{4}\s*$")
_CONTACT_JUNK = re.compile(r"@|https?://|www\.|\+\s?\d|\d{2,4}[-.)]\s?\d{3,4}[-.]\d{4}", re.I)
_INSTITUTION = re.compile(r"univ|institut|college|hospital|depart|dept|school|cent(?:er|re)|laborator|research|"
                          r"agency|ministry|academy|corporation|company|foundation|faculty|clinic|division|office|"
                          r"council|association|bureau|대학|연구|병원|센터|기술원|공사", re.I)
_MAIL_ADDR = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_DOI = re.compile(r"doi\.org/(10\.\S+)", re.I)
_MAIL, _OPEN, _CLOSE = "\x03", "\x01", "\x02"
# The template's assets in <head>: the vendor's /_script/ and /_style/ folders (42 of the 43 sites in the samples),
# and adj.or.kr's skin (/js/common.js, /js/simpletab.min.js). Every page of the 1,892 stored ones that carries
# div.fulltext-wrap has one, so the whole-tree claim runs only behind it (#2239: under 0.5 ms a page it does not claim).
_HEAD_ASSET = re.compile(r"/_(?:script|style)/|/js/(?:common|simpletab)\b", re.I)


def _marks(text):
    """Markers in a superscript or after a name: '1*' -> {'1', '*'}, '1,2)' -> {'1', '2'}, '***' -> {'***'}."""
    return set(_MARK.findall(text or ""))


def _clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def _lines(tag):
    """The tag's children split at <br>, each line a list of nodes."""
    lines, line = [], []
    for child in tag.children:
        if isinstance(child, Tag) and child.name == "br":
            lines.append(line)
            line = []
        else:
            line.append(child)
    lines.append(line)
    return lines


def _line_text(nodes):
    return _clean("".join(n.get_text() if isinstance(n, Tag) else str(n) for n in nodes))


def _clean_affiliation(text):
    """An affiliation line without its e-mail and a phone number glued to its end; None when it is only a name."""
    text = _PHONE_TAIL.sub("", _EMAIL_IN_PARENS.sub("", _EMAIL.sub("", text))).strip(" ,;")
    return None if not text or _NAME_LIKE.match(text) else text


class KoreanArticlePhp(PublisherParser):
    parser_name = "korean_article_php"
    prefer_publisher_authors_over_generic = True

    def _wrap(self):
        """div.fulltext-wrap holding the byline, found once per parser; the cheap <head> asset test comes first."""
        if "_wrap_found" not in self.__dict__:
            self._wrap_found = self._find_wrap()
        return self._wrap_found

    def _find_wrap(self):
        head = _sx.child(self.soup, "head")
        if head is not None and not any(_HEAD_ASSET.search(t.get("href") or t.get("src") or "")
                                        for t in _sx.find_all(head, ["link", "script"])):
            return None  # no template asset in <head>: not this template (a page with no <head> gets the full test)
        wrap = _sx.select_one(self.soup, "div.fulltext-wrap")
        if wrap and _sx.select_one(wrap, "div.ft-author") and _sx.select_one(wrap, "div.ft-author-aff"):
            return wrap
        return None

    def is_publisher_specific_parser(self):
        return self._wrap() is not None

    def _byline_block(self):
        """The English byline block when it names anyone, else the Korean one."""
        wrap = self._wrap()
        if wrap is None:
            return None
        blocks = [_sx.select_one(wrap, "#engInfo"), _sx.select_one(wrap, "#korInfo")]
        for block in [b for b in blocks if b is not None] or [wrap]:
            author = _sx.select_one(block, "div.ft-author")
            if author and _clean(author.get_text()):
                return block
        return None

    def authors_found(self):
        return self._byline_block() is not None

    def _parse_byline(self, author_tag):
        # the first line that names anyone: a second line repeats the byline in Korean (adj.or.kr)
        for nodes in _lines(author_tag):
            flat, addrs = "", []  # a mail icon is _MAIL<index into addrs>_MAIL
            for node in nodes:
                if isinstance(node, NavigableString):
                    flat += str(node)
                elif node.name == "sup":
                    flat += _OPEN + node.get_text().replace(",", " ") + _CLOSE
                    if a := _sx.select_one(node, 'a[href^="mailto:" i]'):  # "Amanov<sup>2,</sup><sup>*<a mailto></sup>"
                        addrs.append(a.get("href", "")[7:].strip().lower())
                        flat += f"{_MAIL}{len(addrs) - 1}{_MAIL}"
                elif node.name == "a" and (node.get("href") or "").lower().startswith("mailto:"):
                    addrs.append(node["href"][7:].strip().lower())
                    flat += f"{_MAIL}{len(addrs) - 1}{_MAIL}"
                elif node.name == "a" and "orcid.org" in (node.get("href") or ""):
                    continue
                else:
                    flat += node.get_text()
            authors = []
            for piece in flat.split(","):
                marks = set()
                for sup in re.findall(_OPEN + "(.*?)" + _CLOSE, piece):
                    marks |= _marks(sup)
                text = re.sub(_OPEN + ".*?" + _CLOSE, "", piece)
                mails = {addrs[int(i)] for i in re.findall(_MAIL + r"(\d+)" + _MAIL, text)}  # "" for an empty href
                text = re.sub(_MAIL + r"\d+" + _MAIL, "", text)
                marks |= set(_SYMBOLS.findall(text))
                name = _clean(_SYMBOLS.sub("", text))
                name = re.sub(r"^and\s+", "", name).strip(" .;")
                if not name or _DEGREE.match(name):
                    if authors:  # "Hojin Jeong, PT, PhD<sup>a</sup>": the markers after a degree are the author's
                        authors[-1]["marks"] |= marks
                        authors[-1]["mails"] |= mails
                    continue
                authors.append({"name": name, "marks": marks, "mails": mails})
            if authors:
                return authors
        return []

    @staticmethod
    def _parse_affiliations(aff_tag):
        """[(markers, text)] per affiliation line; a line ending in a comma runs on into the next unmarked line."""
        rows = []
        for nodes in _lines(aff_tag):
            marks, rest = set(), []
            for node in nodes:
                if isinstance(node, Tag) and node.name == "sup" and not _line_text(rest):
                    marks |= _marks(node.get_text())
                else:
                    rest.append(node)
            text = _line_text(rest)
            if not text:
                continue
            if rows and not marks and rows[-1][1].endswith(","):
                rows[-1] = (rows[-1][0], rows[-1][1] + " " + text)
            else:
                rows.append((marks, text))
        return [(marks, text) for marks, text in ((m, _clean_affiliation(t)) for m, t in rows) if text]

    @staticmethod
    def _author_block_affiliation(author_tag, byline):
        """An empty div.ft-author-aff, and the names' own block carries the shared affiliation on the line after them:
        "Dong-Chun Cheong*, Jin-Jae Lee<br/>Jeollabuk-do Agricultural Research and Extension Services, Iksan 54591,
        Korea<br/><br/>정 동춘*, 이 진재<br/>전라북도농업기술원". Only a line that names an institution and has no
        marker or link: a line of names (the byline again in Korean, adj.or.kr: "Cho Eunji*<br/>조 은지*") is not one."""
        lines = [nodes for nodes in _lines(author_tag) if _line_text(nodes)]
        if len(lines) < 2 or not byline or byline[0]["name"] not in _line_text(lines[0]):
            return []
        nodes, text = lines[1], _line_text(lines[1])
        if (any(isinstance(n, Tag) and (n.name in ("sup", "a") or _sx.find(n, ["sup", "a"])) for n in nodes)
                or _SYMBOLS.search(text) or not _INSTITUTION.search(text)):
            return []
        text = _clean_affiliation(text)
        return [(set(), text)] if text else []

    def _note_lines(self, block):
        """(nodes, text) of every non-empty line of the author notes (div.ft-author-cor, div.ft-author-note)."""
        wrap = self._wrap()
        notes = _sx.select(block, "div.ft-author-cor, div.ft-author-note") or _sx.select(wrap, 
            "div.ft-author-cor, div.ft-author-note")
        return [(nodes, text) for note in notes for nodes in _lines(note) if (text := _line_text(nodes))]

    def _corresponding_notes(self, block):
        """(markers, lines) of the note lines that say 'corresponding' (or 'reprint', 교신)."""
        marks, lines = set(), []
        for nodes, text in self._note_lines(block):
            if not _CORRESPONDING.search(text):
                continue
            lines.append(text)
            for node in nodes:
                if isinstance(node, Tag) and node.name == "sup":
                    marks |= _marks(node.get_text())
            if lead := re.match(r"\s*([*†‡§¶#]+)", text):
                marks.add(lead.group(1))
        return marks, lines

    @staticmethod
    def _named_in(name, lines):
        """The note prints the name, in byline order or surname first ('Kim, Hwan')."""
        tokens = re.findall(r"\w+", name.lower().replace("-", ""))
        if len(tokens) < 2:  # one word ("Kim") would match too much
            return False
        for line in lines:
            words = re.findall(r"\w+", line.lower().replace("-", ""))
            for seq in (tokens, tokens[-1:] + tokens[:-1]):
                n = len(seq)
                if any(words[i:i + n] == seq for i in range(len(words) - n + 1)):
                    return True
        return False

    def _korean_marked_corresponding(self, n_authors):
        """Byline positions a 교신저자 (or 'corresponding') affiliation line marks, in either block: the line's marker
        must belong to exactly one author of that block's byline, and that byline must be as long as ours."""
        wrap = self._wrap()
        found = set()
        for block in [b for b in (_sx.select_one(wrap, "#engInfo"), _sx.select_one(wrap, "#korInfo")) if b is not None]:
            author_tag, aff_tag = _sx.select_one(block, "div.ft-author"), _sx.select_one(block, "div.ft-author-aff")
            if not (author_tag and aff_tag):
                continue
            byline = self._parse_byline(author_tag)
            if len(byline) != n_authors:
                continue
            for marks, text in self._parse_affiliations(aff_tag):
                if not (marks and _CORRESPONDING.search(text)):
                    continue
                holders = [i for i, a in enumerate(byline) if a["marks"] & marks]
                if len(holders) == 1:
                    found.add(holders[0])
        return found

    @staticmethod
    def _note_affiliation(name, lines):
        """The address after the author's name in a note 'Corresponding Author : Kim, Minjun, <title> <address>
        Tel : ...', without the title, the contact details and any e-mail. Only an address that names an institution
        and holds no phone number, e-mail or URL ("Cheong Dong Chun +82-63-290-6077>solano@korea.kr" gives none)."""
        parts = re.findall(r"\w+", name)
        if len(parts) < 2:
            return None
        for line in lines:
            lead = _COR_LEAD.search(line)
            if not lead:
                continue
            rest = line[lead.end():]
            for seq in (parts, parts[-1:] + parts[:-1]):
                m = re.match(r"\W*" + r"[\s,\-]*".join(map(re.escape, seq)) + r"\b[\s,]*", rest, re.I)
                if m:
                    text = _CONTACT.sub("", rest[m.end():])
                    text = _EMAIL_IN_PARENS.sub("", _EMAIL.sub("", _ROLE.sub("", text))).strip(" ,;")
                    return text if _INSTITUTION.search(text) and not _CONTACT_JUNK.search(text) else None
        return None

    def parse_authors(self):
        block = self._byline_block()
        if block is None:
            return []
        author_tag = _sx.select_one(block, "div.ft-author")
        byline = self._parse_byline(author_tag)
        aff_tag = _sx.select_one(block, "div.ft-author-aff")
        affs = (self._parse_affiliations(aff_tag) if aff_tag else []) or self._author_block_affiliation(
            author_tag, byline)
        marked = [(m, t) for m, t in affs if m]
        unmarked = [t for m, t in affs if not m]
        aff_marks = set().union(*[m for m, _ in marked]) if marked else set()

        cor_marks, cor_lines = self._corresponding_notes(block)
        cor_marks -= aff_marks  # a marker that also links an affiliation can't tell us who corresponds
        every_mail = all(a["mails"] for a in byline)
        note_mails = set(_MAIL_ADDR.findall(" ".join(cor_lines).lower()))
        kor_cor = self._korean_marked_corresponding(len(byline))
        # a symbol no note line explains: with a mail icon on a sole author it marks the corresponding author
        # ("Emiru Birhane Hizikias<sup>*<a mailto></sup>"), never when a note leads with it ("* 이 논문은 ...")
        explained = {m.group(1) for _, t in self._note_lines(block) if (m := re.match(r"\s*([*†‡§¶#]+)", t))}

        authors = []
        for i, a in enumerate(byline):
            if marked:
                mine = [t for m, t in marked if m & a["marks"]] or list(unmarked)
            elif len(unmarked) == len(byline):
                mine = [unmarked[i]]
            else:
                mine = list(unmarked)  # one shared affiliation, or a list the page does not link to anyone
            corresponding = bool(cor_lines) and (bool(a["marks"] & cor_marks) or self._named_in(a["name"], cor_lines)
                                                 or len(byline) == 1)
            # a mail icon on some authors only, when the note gives no e-mail or gives this author's (icons on two of
            # three authors, the note names one address: only that one)
            if a["mails"] and not every_mail and (not note_mails or any(
                    n in m or m in n for m in a["mails"] if m for n in note_mails)):
                corresponding = True
            if (len(byline) == 1 and a["mails"] and not cor_lines
                    and {m for m in a["marks"] if _SYMBOLS.fullmatch(m)} - aff_marks - explained):
                corresponding = True
            if i in kor_cor:
                corresponding = True
            if not affs and cor_lines and (addr := self._note_affiliation(a["name"], cor_lines)):
                mine = [addr]
            authors.append({"name": a["name"], "affiliations": mine, "is_corresponding": corresponding})
        return authors

    def parse_references(self):
        box = _sx.select_one(self.soup, "div.ft-reference")
        if box is None:
            return [], False
        lists = _sx.find_all(box, "ol")
        items = lists[0].find_all("li", recursive=False) if lists else []
        refs = []
        for i, li in enumerate(items, 1):
            doi = None
            for a in _sx.find_all(li, "a", href=True):
                if m := _DOI.search(a["href"]):
                    doi = m.group(1).rstrip(".")
                    break
            raw = _clean(li.get_text(" "))
            if raw:
                refs.append({"position": i, "raw": raw, "doi": doi})
        start = lists[0].get("start") if lists else None
        complete = bool(refs) and len(lists) == 1 and len(refs) == len(items) and (
            start is None or str(start).strip() in ("", "1"))
        return refs, complete

    def parse_acknowledgments(self):
        texts = []
        for ack in _sx.select(self.soup, "div.fulltext-wrap div.ack, div#article-body div.ack"):
            for p in _sx.find_all(ack, "p"):
                if text := _clean(p.get_text(" ")):
                    texts.append(text)
            if texts:
                break
        return "\n".join(texts) or None

    def parse(self):
        references, complete = self.parse_references()
        return {
            "authors": self.parse_authors(),
            # the abstract is left to parse_page's readers (div.ft-abstract under its "Abstract" heading), as before
            "abstract": None,
            "acknowledgments": self.parse_acknowledgments(),
            "references": references or None,
            "references_complete": complete,
        }

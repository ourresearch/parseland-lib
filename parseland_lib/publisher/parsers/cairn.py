from parseland_lib import soup_index as _sx
import copy
import re
from urllib.parse import unquote

from bs4 import Tag

from parseland_lib.publisher.parsers.generic import GenericPublisherParser
from parseland_lib.publisher.parsers.parser import PublisherParser
from parseland_lib.publisher.parsers.utils import squash


class CAIRN(PublisherParser):
    parser_name = "cairn"

    # Both Cairn templates print the reference list the same way (oxjob #2268): one <li class="refbiblio" id="rbN">
    # per entry, numbered from rb1, in <section id="decoupe-bibliographie">.
    _REFERENCE_ITEMS = "section#decoupe-bibliographie li.refbiblio"
    _ENTRY_ID = re.compile(r"^rb(\d+)$")
    # the list's own title printed as its first entry ("BIBLIOGRAFÍA"): not a reference, and not a gap in the list
    _HEADING_ENTRY = re.compile(r"^(?:bibliograf[ií]a|bibliograph(?:ie|y)|r[ée]f[ée]rences(?: bibliographiques)?|"
                                r"works cited)\W*$", re.I)
    _MORE_MARKER = re.compile(r"\b(?:voir|afficher) (?:plus|la suite)\b|\b(?:show|load|view) (?:all|more)\b", re.I)

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url('cairn.info')

    def authors_found(self):
        # The old template's byline is div.auteur. The current one (shs. / stm. / droit.cairn.info) prints the byline
        # without markup: its pages are taken only for their reference list, the rest stays the generic parser's.
        if getattr(self, "_claimed", None) is None:
            self._claimed = self._might_claim() and self._claim()
        return self._claimed

    def _claim(self):
        return bool(_sx.select(self.soup, 'div.auteur')) or bool(
            self.is_publisher_specific_parser() and _sx.select_one(self.soup, self._REFERENCE_ITEMS))

    def _might_claim(self):
        """False only when _claim() is surely False: no tag has a class naming "auteur" or an id naming
        "decoupe-bibliographie" (either, in any case). One plain walk of the tree, about a tenth of what the two
        selects cost: every PublisherParser is asked authors_found() on every DOI page, so this is paid on every page
        (oxjob #2239's per-page CPU budget). It can't be a <head>-only test: div.auteur is also the byline on
        non-Cairn (Lodel) pages, which this parser has always claimed."""
        classed = _sx.class_tags(self.soup, lambda name: "auteur" in name.lower())
        named = _sx.id_tags(self.soup, lambda value: "decoupe-bibliographie" in value.lower())
        # (an index has the tags whose class names or id may pass: a name in a class list, or its value split at
        # white space, holds "auteur" when the list's names joined by spaces do, the word having no space)
        for el in self.soup.descendants if classed is None or named is None else classed + named:
            if not isinstance(el, Tag) or not el.attrs:
                continue
            classes = el.attrs.get("class")
            if classes and "auteur" in (" ".join(classes) if isinstance(classes, list) else str(classes)).lower():
                return True
            el_id = el.attrs.get("id")
            if el_id and "decoupe-bibliographie" in (" ".join(el_id) if isinstance(el_id, list) else str(el_id)).lower():
                return True
        return False

    def parse_authors(self):
        author_tags = _sx.select(self.soup, 'div.auteur')
        authors = []
        for author_tag in author_tags:
            name = ' '.join([tag.text for tag in _sx.select_one(author_tag, '.nompers').children if len(tag.text) > 2])
            affs = []
            aff_raw = ''
            if aff_raw_tag := _sx.select_one(author_tag, 'div.affiliation'):
                aff_raw = aff_raw_tag.text
                aff = aff_raw_tag.text.split('E-mail')[0]
                affs = [aff]
            authors.append({'name': name, 'affiliations': affs, 'is_corresponding': 'correspondant' in aff_raw})
        return authors

    def parse(self):
        if _sx.select(self.soup, 'div.auteur'):
            result = {'authors': self.parse_authors() or self.parse_author_meta_tags(),
                      'abstract': self.parse_abstract_meta_tags()}
        else:
            # current template: the same authors and abstract the generic parser gives these pages (citation_* tags)
            result = dict(GenericPublisherParser(self.soup).parse())
        if self.is_publisher_specific_parser():
            references, complete = self._references()
            if references:
                result.update(references=references, references_complete=complete)
        return result

    def _references(self):
        """(references, references_complete). Complete only when the entry ids run rb1..rbN with no gap, every list
        item in the section is an entry, and nothing in the section says there are more."""
        # imported here: back_matter imports this package, which imports every parser module
        from parseland_lib.back_matter import _clean_doi, _pick_doi, _printed_doi

        section = _sx.select_one(self.soup, "section#decoupe-bibliographie")
        if section is None:
            return None, False
        refs, numbers, skipped = [], [], False
        for item in _sx.select(section, "li.refbiblio"):
            found = self._ENTRY_ID.match(item.get("id") or "")
            numbers.append(int(found.group(1)) if found else None)
            item = copy.copy(item)
            for button in _sx.select(item, "a.reference-vers-autre-contenu"):  # "En ligne": a link to Cairn's copy
                button.decompose()
            raw = squash(item.get_text())
            if self._HEADING_ENTRY.match(raw):
                continue
            if not raw:
                skipped = True
                continue
            link = _sx.find(item, "a", href=re.compile(r"doi\.org/10\."))
            doi = _pick_doi(_clean_doi(unquote(link["href"])) if link is not None else None, _printed_doi(raw))
            refs.append({"position": len(refs) + 1, "raw": raw, "doi": doi})
        if not refs:
            return None, False
        whole = (not skipped and numbers == list(range(1, len(numbers) + 1))
                 and len(_sx.find_all(section, "li")) == len(numbers)
                 and not _sx.find(section, string=self._MORE_MARKER))
        return refs, whole


def cairn_abstracts(soup):
    """(english, first) abstracts of a current-template Cairn page (shs. / stm. / droit.cairn.info), each None when
    the page prints none. The template prints each language version in ``div#article-resume div.resume.lang-XX``
    (the text in ``div.corps``, after a "Résumé" / "Summary" heading), and only the French one in the
    citation_abstract tag, which is empty on some pages. A book or issue page prints the volume's description in a
    framed box under a "Présentation" heading instead."""
    english = first = None
    for block in soup.select("div#article-resume div.resume"):
        body = block.select_one("div.corps")
        text = _paragraphs(body) if body is not None else ""
        if not text:
            continue
        first = first or text
        if "lang-en" in (block.get("class") or []) and english is None:
            english = text
    if first is None:
        for heading in soup.find_all("h2"):
            if squash(heading.get_text()) != "Présentation":
                continue
            box = heading.find_next_sibling()
            if box is not None and "shadow-frame" in (box.get("class") or []):
                first = _paragraphs(box) or None
            break
    return english, first


def _paragraphs(block):
    paras = [squash(p.get_text()) for p in block.find_all(["p", "li"])]
    return "\n".join(p for p in paras if p) if any(paras) else squash(block.get_text())

from parseland_lib import soup_index as _sx
import re

from parseland_lib.publisher.parsers.parser import PublisherParser

# A reference's own number at the start of its text: "(1) ", "1) ", "1. ", "[1] ". Stripped only when it equals
# the entry's position, so a year or a volume number at the start of a reference is never taken for one.
_LEADING_NUMBER = re.compile(r'^\s*(?:[(（](\d{1,4})[)）]|\[(\d{1,4})\]|(\d{1,4})\s*[.)）．])\s*')
_DOI = re.compile(r'\b(10\.\d{4,9}/[^\s"<>]+)')
_STATED_COUNT = re.compile(r'\((\d{1,5})\)\s*$')


class JSME(PublisherParser):
    """J-STAGE (www.jstage.jst.go.jp) article pages, every society on the platform."""
    parser_name = "japan_society_of_mechanical_engineers"

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url('www.jstage')

    def authors_found(self):
        return bool(_sx.select(self.soup, '.global-authors-name-tags a'))

    def parse_abstract(self):
        p_tags = self.soup.select('#article-overiew-abstract-wrap p')
        # a structured abstract prints each part in its own <p>, opened by its bold label ("<b>目的：</b>",
        # "<b>Methods:</b>"): all of them, one per line
        # (a paragraph with no label continues the part before it)
        parts = [tag for tag in p_tags if len(tag.text.strip()) > 3]
        labelled = [tag for tag in parts if (b := tag.find('b')) is not None
                    and tag.get_text().lstrip().startswith(b.get_text().strip())
                    and re.match(r'\s*[:：]', tag.get_text().lstrip()[len(b.get_text().strip()):] or '') is not None
                    or (b is not None and re.search(r'[:：]\s*$', b.get_text()) and
                        tag.get_text().lstrip().startswith(b.get_text().strip()))]
        if len(labelled) >= 2 and parts[0] in labelled and len({id(tag.parent) for tag in parts}) == 1:
            return '\n'.join(tag.text.strip() for tag in parts)
        for tag in p_tags:
            if len(tag.text) > 3:
                return tag.text
        return None

    def stated_reference_count(self):
        """The length J-STAGE states for the list: the article menu's 'References (9)' / '引用文献 (9)' link, or the
        (hidden) heading of the references section."""
        for tag in (_sx.select(self.soup, 'a[href="#article-overiew-references-wrap"]')
                    + _sx.select(self.soup, '#article-overiew-references-wrap .section-title-18')):
            m = _STATED_COUNT.search(tag.get_text(' ', strip=True))
            if m:
                return int(m.group(1))
        return None

    def parse_references(self):
        """(references, references_complete), oxjob #2223 under #2215's contract. J-STAGE prints the list only in
        citation_reference meta tags (the page's own list is filled in by script). Complete only when the count the
        page states equals the tags read."""
        raws = [m.get('content', '').strip() for m in _sx.select(self.soup, 'meta[name="citation_reference"]')]
        raws = [r for r in raws if r]
        if not raws:
            return None, False
        references, numbers = [], []
        for position, raw in enumerate(raws, start=1):
            m = _LEADING_NUMBER.match(raw)
            number = int(next(g for g in m.groups() if g)) if m else None
            numbers.append(number)
            if number == position:
                raw = raw[m.end():].strip()
            doi = _DOI.search(raw)
            references.append({'position': position, 'raw': raw,
                               'doi': doi.group(1).rstrip('.,;)]') if doi else None})
        # Whole only on positive evidence: the stated count equals the tags, and the entries' own numbers, when they
        # carry any, run 1..n. Gaps (a paper's notes numbered with its references) or one reference split over two
        # tags ('2)' at position 3) mean the tags are not one entry per reference: not provably whole.
        # An entry with no number among numbered ones is a reference J-STAGE wrote out as key=value fields
        # ("citation_author=...; citation_title=..."), when every number present stands at its own position. Those
        # entries hold fields, not the printed reference: a list of many such is not one to take whole.
        unnumbered = [raw for n, raw in zip(numbers, raws) if n is None]
        numbered_in_order = all(n is None for n in numbers) or numbers == list(range(1, len(numbers) + 1)) or (
            all(n is None or n == i for i, n in enumerate(numbers, start=1))
            and all('citation_' in raw for raw in unnumbered) and len(unnumbered) * 10 <= len(numbers))
        return references, self.stated_reference_count() == len(references) and numbered_in_order

    def _fill_unnamed_entry_affiliations(self, authors):
        """Older records list the institution under an author-info entry with no name ("著者所属：X" / "Author's
        Organization：X" beside a blank name): when no named entry carries one, it is every author's."""
        if not authors or any(a.get('affiliations') for a in authors):
            return
        unnamed = []
        for item in self.soup.select('ul.accodion_body_ul > li'):
            name = item.find('span')
            info = item.select_one('p.accordion_affilinfo')
            if info is None:
                continue
            lines = [re.sub(r'\s+', ' ', t).strip() for t in info.get_text('\n').split('\n')]
            lines = [re.sub(r"^(?:著者所属|Author's Organization)\s*[:：]?\s*", "", t) for t in lines]
            lines = [t for t in lines if t]
            if name is not None and name.get_text(strip=True):
                if lines:
                    return  # a named entry has its own institution: not this shape
                continue
            unnamed += lines
        unnamed = list(dict.fromkeys(unnamed))
        # one author only: with several, an unnamed entry doesn't say whose institution it is
        if unnamed and len(authors) == 1:
            for a in authors:
                a['affiliations'] = list(unnamed)

    def parse(self):
        authors = self.parse_author_meta_tags()
        author_tags = _sx.select(self.soup, '.global-authors-name-tags a')
        for author_tag in author_tags:
            if '*' in author_tag.text:
                for author in authors:
                    if author['name'] in author_tag.text:
                        author['is_corresponding'] = True
        self._fill_unnamed_entry_affiliations(authors)
        references, references_complete = self.parse_references()
        return {'authors': authors, 'abstract': self.parse_abstract(),
                'acknowledgments': None, 'funding_statement': None,
                'references': references, 'references_complete': references_complete}

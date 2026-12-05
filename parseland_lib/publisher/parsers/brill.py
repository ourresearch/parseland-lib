from parseland_lib import soup_index as _sx
from parseland_lib.publisher.parsers.parser import PublisherParser


class Brill(PublisherParser):
    parser_name = "brill"

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url('brill.com')

    def authors_found(self):
        return bool(_sx.select(self.soup, 'div.contributor-line'))

    def parse_authors(self):
        authors_block = _sx.select_one(self.soup, 'div.contributor-line')
        # On a part of a book (front or back matter, index, chapter) this line can be the book's "Editors:", who are
        # not the part's authors (#1943's rule); a whole book's page (/title/) keeps them (oxjob #2251).
        label = _sx.select_one(authors_block, 'span.creator-type-label')
        if label and 'editor' in label.get_text().lower() and not self.domain_in_meta_og_url('/title/'):
            return []
        author_tags = _sx.select(authors_block, '.contributor-details')
        authors = []
        for author_tag in author_tags:
            if name_tag := _sx.select_one(author_tag, 'span.contributor-details-link'):
                name = name_tag.text
                affiliations = [aff.text for aff in
                                _sx.select(author_tag, 'span.institution')]
                is_corresponding = None
                authors.append({'name': name,
                                'affiliations': affiliations,
                                'is_corresponding': is_corresponding})
        return authors

    def parse_abstract(self):
        if abs_tag := _sx.select_one(self.soup, 'section.abstract'):
            return '\n'.join([p.text for p in _sx.select(abs_tag, 'p')])
        return None

    def parse(self):
        return {'authors': self.parse_authors(),
                'abstract': self.parse_abstract()}

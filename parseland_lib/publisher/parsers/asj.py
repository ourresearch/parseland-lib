from parseland_lib import soup_index as _sx
from parseland_lib.publisher.parsers.parser import PublisherParser


class TheAstronomicalJournal(PublisherParser):
    parser_name = "the_astronomical_journal"

    def is_publisher_specific_parser(self):
        return self.substr_in_citation_journal_title('Astronomical Journal')

    def authors_found(self):
        return bool(_sx.select(self.soup, 'li.author'))

    def parse_authors(self):
        author_tags = _sx.select(self.soup, 'li.author')
        authors = []
        for author_tag in author_tags:
            name = _sx.select_one(author_tag, 'a').text.strip()
            affs = []
            if aff_tag := _sx.select_one(author_tag, 'span.affiliation'):
                affs.append(aff_tag.text.strip(' ,()'))
            authors.append({
                'name': name,
                'is_corresponding': None,
                'affiliations': affs
            })
        return authors

    def parse(self):
        return {'authors': self.parse_authors(),
                'abstract': self.parse_abstract_meta_tags()}

from parseland_lib import soup_index as _sx
from bs4 import NavigableString

from parseland_lib.elements import Author, Affiliation, AuthorAffiliations
from parseland_lib.publisher.parsers.parser import PublisherParser
from parseland_lib.publisher.parsers.utils import name_in_text


class APSPhysics(PublisherParser):
    parser_name = "aps_physics"

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url('physics.aps.org')

    def authors_found(self):
        return bool(_sx.select(self.soup, '.author div'))

    def parse_authors(self):
        author_tags = _sx.select(self.soup, '.author div')
        authors = []
        for author_tag in author_tags:
            name = _sx.find(author_tag, 'a').text.strip()
            affs = [aff_tag.text.strip() for aff_tag in _sx.select(author_tag, 'ul li')]
            authors.append({
                'name': name,
                'affiliations': affs,
                'is_corresponding': None
            })
        return authors

    def parse(self):
        return {
            'authors': self.parse_authors(),
            'abstract': self.parse_abstract_meta_tags()
        }
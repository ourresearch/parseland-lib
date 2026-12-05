from parseland_lib import soup_index as _sx
from parseland_lib.publisher.parsers.parser import PublisherParser


class InderScience(PublisherParser):
    parser_name = "inderscience"

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url('inderscienceonline.com')

    def authors_found(self):
        return bool(_sx.select(self.soup, 'div[class*=tab-mobile]'))

    def parse_authors(self):
        authors = []
        for author_tag in _sx.select(self.soup, 'div[class*=tab-mobile]'):
            name = _sx.find(author_tag, 'a').text
            is_corresponding = None
            info_tag = _sx.select_one(author_tag, '.author-info')
            _sx.select_one(info_tag, '.bottom-info').decompose()
            authors.append({
                'name': name,
                'affiliations': [info_tag.text.strip()],
                'is_corresponding': is_corresponding,
            })
        return authors

    def parse_abstract(self):
        if abs_tag := _sx.select_one(self.soup, '.abstractInFull p'):
            return abs_tag.text
        return None

    def parse(self):
        return {'authors': self.parse_authors(),
                'abstract': self.parse_abstract_meta_tags()}

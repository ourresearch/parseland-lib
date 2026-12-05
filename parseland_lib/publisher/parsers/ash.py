from parseland_lib import soup_index as _sx
from parseland_lib.publisher.parsers.parser import PublisherParser
from parseland_lib.publisher.parsers.utils import is_h_name, is_h_tag


class AmericanSocietyOfHematology(PublisherParser):
    parser_name = "american_society_of_hematology"

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url('ashpublications.org')

    def authors_found(self):
        return bool(_sx.select(self.soup, '.al-author-name'))

    def parse_authors(self):
        author_tags = _sx.select(self.soup, '.al-author-name')
        authors = []
        for author_tag in author_tags:
            name = _sx.find(author_tag, 'a').text
            author = {'name': name, 'affiliations': [], 'is_corresponding': bool(_sx.select_one(author_tag, '.info-card-footnote'))}
            aff_tags = _sx.select(author_tag, '.info-card-affilitation .aff')
            for aff_tag in aff_tags:
                label = _sx.find(aff_tag, 'span')
                label.decompose()
                author['affiliations'].append(aff_tag.text)
            authors.append(author)
        return authors

    def parse_abstract(self):
        if abs_heading := _sx.find_where(self.soup, is_h_name, lambda tag: tag.text.lower() == 'abstract', lambda tag: is_h_tag(tag) and tag.text.lower() == 'abstract'):
            if abs_tag := abs_heading.find_next_sibling('div'):
                return abs_tag.text

        return None

    def parse(self):
        return {'authors': self.parse_authors(), 'abstract': self.parse_abstract()}



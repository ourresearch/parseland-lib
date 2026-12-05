from parseland_lib import soup_index as _sx
from parseland_lib.publisher.parsers.parser import PublisherParser


class MaryAnnLiebert(PublisherParser):
    parser_name = "mary_ann_liebert"

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url('liebertpub.com')

    def authors_found(self):
        return bool(_sx.select(self.soup, 'div[class*=tab-mobile]'))

    def parse_authors(self):
        author_tags = _sx.select(self.soup, 'div[class*=tab-mobile]')
        authors = []
        for author_tag in author_tags:
            name = _sx.find(author_tag, 'span').text
            author = {'name': name, 'affiliations': [], 'is_corresponding': bool(_sx.select(author_tag, 'i.icon-Email'))}
            aff_tags = _sx.select_one(author_tag, 'p.author-type').find_next_siblings('p')
            for aff_tag in aff_tags:
                if bool(aff_tag.text):
                    author['affiliations'].append(aff_tag.text)
            authors.append(author)
        return authors

    def parse(self):
        if abs_tags := _sx.select(self.soup, '.abstractInFull p'):
            abs_txt = '\n'.join([tag.text for tag in abs_tags])
        else:
            abs_txt = None
        return {'authors': self.parse_authors(), 'abstract': abs_txt}

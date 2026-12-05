from parseland_lib import soup_index as _sx
import json

from parseland_lib.publisher.parsers.parser import PublisherParser
from parseland_lib.publisher.parsers.utils import remove_parents


_SHOW_MORE = lambda tag: 'Show more' in tag.text  # noqa: E731


class Hindawi(PublisherParser):
    parser_name = "hindawi"

    def is_publisher_specific_parser(self):
        return self.domain_in_canonical_link('hindawi.com')

    def authors_found(self):
        return bool(_sx.select(self.soup, '.article_authors') or _sx.select(self.soup, 
            '.articleHeader__authors'))

    def parse_affiliations_1(self):
        affs = {}
        if show_more_btn := remove_parents(
                _sx.find_all_where_text(self.soup, 'Show more', False, _SHOW_MORE, _SHOW_MORE)):
            affs_tag = show_more_btn[0].previous_sibling
            affs_tags = _sx.find_all(affs_tag, 'p')
            for tag in affs_tags:
                sup = tag.sup.text
                name = tag.span.text
                affs[sup] = name
        return affs

    def parse_authors(self):
        authors = []
        affs = self.parse_affiliations_1()
        author_tags = _sx.select(self.soup, '.article_authors > span')
        for tag in author_tags:
            name = tag.next_element.text
            author = {'name': name, 'affiliations': [],
                      'is_corresponding': bool(
                          _sx.select_one(tag, 'a[href*=mailto]'))}
            sups = tag.sup
            for sup in sups:
                if sup.text and sup.text.isnumeric():
                    author['affiliations'].append(affs[sup.text])
            authors.append(author)
        return authors

    def parse_abstract(self):
        return _sx.select_one(self.soup, '#abstract').find_next_sibling('p').text

    @staticmethod
    def format_aff(aff_obj):
        return ', '.join([line for line in aff_obj['addrLines'][0].values()])

    def parse_json(self):
        authors = []
        data_tag = _sx.select_one(self.soup, 'script#__NEXT_DATA__')
        j = json.loads(data_tag.text)
        article_obj = j['props']['pageProps']['article']
        article_obj['affiliations'] = sorted(article_obj['affiliations'], key=lambda obj: obj['affId'])
        for author in article_obj['authors']:
            auth = {'name': f'{author["givenName"]} {author["surName"]}',
                    'affiliations': [],
                    'is_corresponding': bool(author.get('email'))}
            for aff_sup in author['affSup']:
                auth['affiliations'].append(self.format_aff(
                    article_obj['affiliations'][aff_sup['affId'] - 1]))

            authors.append(auth)
        return {'authors': authors, 'abstract': article_obj['abstract']}

    def parse(self):
        try:
            return self.parse_json()
        except Exception:
            pass
        return {'authors': self.parse_authors(),
                'abstract': self.parse_abstract()}

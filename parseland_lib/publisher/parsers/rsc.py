from parseland_lib import soup_index as _sx
import re

from parseland_lib.publisher.parsers.parser import PublisherParser
from parseland_lib.publisher.parsers.utils import is_h_tag


class RSC(PublisherParser):
    parser_name = "rsc"

    def is_publisher_specific_parser(self):
        return (
            self.domain_in_meta_og_url("pubs.rsc.org")
            or self.domain_in_meta_og_url("books.rsc.org")
        )

    def authors_found(self):
        return bool(
            _sx.select(self.soup, '.article__author-link')
            or self._citation_abstract()
            or _sx.select_one(self.soup, '.article-abstract__heading + div p')
            or _sx.select_one(self.soup, '[class*="abstract"] p')
        )

    def parse_affiliations(self):
        aff_tags = _sx.select(self.soup, '.article__author-affiliation')
        affs = {}
        for aff_tag in aff_tags:
            if 'Corresponding authors' in aff_tag.text:
                continue
            sup = _sx.find(aff_tag, 'sup')
            sup_letter = sup.text.strip('\n\r ')
            sup.decompose()
            affs[sup_letter] = next(_sx.find(aff_tag, 
                lambda tag: bool(tag.text.strip())).children).text.strip(
                '\n\r ')
        return affs

    def parse_authors(self):
        author_tags = _sx.select(self.soup, '.article__author-link')
        if not author_tags:
            return self.parse_author_meta_tags()
        affs = self.parse_affiliations()
        authors = []
        for author_tag in author_tags:
            name = re.sub('[\n\r]', ' ', _sx.find(author_tag, 'a').text)
            name = re.sub(' +', ' ', name)
            author = {'name': name, 'affiliations': [],
                      'is_corresponding': '*' in author_tag.text}
            sups = _sx.find_all(author_tag, 'sup')
            sups = [sup.text.split(',') for sup in sups]
            sups = ''.join([item for sublist in sups for item in sublist])
            for letter in sups:
                author['affiliations'].append(affs[letter])
            authors.append(author)
        return authors

    @staticmethod
    def _clean_text(text):
        return re.sub(r'\s+', ' ', text or '').strip()

    def _citation_abstract(self):
        meta = _sx.select_one(self.soup, 'meta[name="citation_abstract"]')
        if not meta:
            return None
        abstract = self._clean_text(meta.get('content'))
        if not abstract or abstract.lower() == "no abstract available":
            return None
        return abstract

    def parse_abstract(self):
        if _sx.select_one(self.soup, 'meta[name="citation_abstract"][content="No abstract available"]'):
            return None
        if citation_abstract := self._citation_abstract():
            return citation_abstract
        paragraphs = _sx.select(self.soup, '.article-abstract__heading + div p')
        if not paragraphs:
            paragraphs = _sx.select(self.soup, '[class*="abstract"] p')
        if paragraphs:
            return " ".join(
                self._clean_text(p.get_text(' ', strip=True))
                for p in paragraphs
                if p.get_text(' ', strip=True)
            )

    def parse(self):
        return {'authors': self.parse_authors(), 'abstract': self.parse_abstract()}

    test_cases = [
        {
            "doi": "10.1039/d0cc04440g",
            "result": [
                {
                    "name": "Daqian Xu",
                    "affiliations": [
                        "State Key Laboratory for Oxo Synthesis and Selective Oxidation Department, Center for Excellence in Molecular Synthesis, Suzhou Research Institute of Lanzhou Institute of Chemical Physics (LICP), Chinese Academy of Sciences, Lanzhou 730000, China",
                        "School of Chemistry and Chemical Engineering, Lanzhou City University, Lanzhou 730070, China",
                    ],
                    "is_corresponding": None,
                },
                {
                    "name": "Qiangsheng Sun",
                    "affiliations": [
                        "State Key Laboratory for Oxo Synthesis and Selective Oxidation Department, Center for Excellence in Molecular Synthesis, Suzhou Research Institute of Lanzhou Institute of Chemical Physics (LICP), Chinese Academy of Sciences, Lanzhou 730000, China"
                    ],
                    "is_corresponding": None,
                },
                {
                    "name": "Jin Lin",
                    "affiliations": [
                        "State Key Laboratory for Oxo Synthesis and Selective Oxidation Department, Center for Excellence in Molecular Synthesis, Suzhou Research Institute of Lanzhou Institute of Chemical Physics (LICP), Chinese Academy of Sciences, Lanzhou 730000, China"
                    ],
                    "is_corresponding": None,
                },
                {
                    "name": "Wei Sun",
                    "affiliations": [
                        "State Key Laboratory for Oxo Synthesis and Selective Oxidation Department, Center for Excellence in Molecular Synthesis, Suzhou Research Institute of Lanzhou Institute of Chemical Physics (LICP), Chinese Academy of Sciences, Lanzhou 730000, China"
                    ],
                    "is_corresponding": None,
                },
            ],
        },
        {
            "doi": "10.1039/d1bm00157d",
            "result": [
                {
                    "name": "Yin-Chu Ma",
                    "affiliations": [
                        "Zhuhai Interventional Medical Center, Zhuhai Precision Medical Center, Zhuhai People's Hospital, Zhuhai Hospital Affiliated with Jinan University, Zhuhai 519000, China"
                    ],
                    "is_corresponding": None,
                },
                {
                    "name": "Xin-Feng Tang",
                    "affiliations": [
                        "School of Life Sciences, University of Science and Technology of China, Hefei 230027, China"
                    ],
                    "is_corresponding": None,
                },
                {
                    "name": "You-Cui Xu",
                    "affiliations": [
                        "School of Life Sciences, University of Science and Technology of China, Hefei 230027, China"
                    ],
                    "is_corresponding": None,
                },
                {
                    "name": "Wei Jiang",
                    "affiliations": [
                        "Zhuhai Interventional Medical Center, Zhuhai Precision Medical Center, Zhuhai People's Hospital, Zhuhai Hospital Affiliated with Jinan University, Zhuhai 519000, China"
                    ],
                    "is_corresponding": None,
                },
                {
                    "name": "Yong-Jie Xin",
                    "affiliations": [
                        "Zhuhai Interventional Medical Center, Zhuhai Precision Medical Center, Zhuhai People's Hospital, Zhuhai Hospital Affiliated with Jinan University, Zhuhai 519000, China"
                    ],
                    "is_corresponding": None,
                },
                {
                    "name": "Wei Zhao",
                    "affiliations": [
                        "Zhuhai Interventional Medical Center, Zhuhai Precision Medical Center, Zhuhai People's Hospital, Zhuhai Hospital Affiliated with Jinan University, Zhuhai 519000, China"
                    ],
                    "is_corresponding": None,
                },
                {
                    "name": "Xu He",
                    "affiliations": [
                        "Zhuhai Interventional Medical Center, Zhuhai Precision Medical Center, Zhuhai People's Hospital, Zhuhai Hospital Affiliated with Jinan University, Zhuhai 519000, China"
                    ],
                    "is_corresponding": None,
                },
                {
                    "name": "Li-Gong Lu",
                    "affiliations": [
                        "Zhuhai Interventional Medical Center, Zhuhai Precision Medical Center, Zhuhai People's Hospital, Zhuhai Hospital Affiliated with Jinan University, Zhuhai 519000, China"
                    ],
                    "is_corresponding": None,
                },
                {
                    "name": "Mei-Xiao Zhan",
                    "affiliations": [
                        "Zhuhai Interventional Medical Center, Zhuhai Precision Medical Center, Zhuhai People's Hospital, Zhuhai Hospital Affiliated with Jinan University, Zhuhai 519000, China"
                    ],
                    "is_corresponding": None,
                },
            ],
        },
    ]

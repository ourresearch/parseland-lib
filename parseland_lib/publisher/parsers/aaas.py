import re

from parseland_lib.elements import AuthorAffiliations
from parseland_lib.publisher.parsers.parser import PublisherParser
from parseland_lib.publisher.parsers.utils import squash

_NOT_AFF_CREDIT = re.compile(r"^with (?:additional )?reporting by\b", re.I)


# American Association for the Advancement of Science
class AAAS(PublisherParser):
    def authors_found(self):
        return bool(
            self.soup.select('div[property=author]')
            or self.soup.select('a.news-article__about-author__title')
        )

    parser_name = "aaas"

    def is_publisher_specific_parser(self):
        return self.domain_in_canonical_link('science.org')

    def parse_authors(self):
        author_tags = self.soup.select('div[property=author]:has(span)')
        if not author_tags:
            news_links = self.soup.select('a.news-article__about-author__title')
            authors = []
            seen = set()
            for link in news_links:
                name = squash(link.get_text(" "))
                if name and name not in seen:
                    seen.add(name)
                    authors.append(AuthorAffiliations(name=name, is_corresponding=None, affiliations=[]))
            return authors

        # Determine corresponding authors without mistaking equal-contribution daggers († -> #afn...) for
        # corresponding marks, and recognizing SPJ/Literatum email links when only a subset of authors has one.
        cor_link_flags = [
            bool(tag.select_one('sup a[href^="#cor"], sup a[href*="corresp"]'))
            for tag in author_tags
        ]
        email_flags = [
            bool(tag.select_one('a[property="email"], a[href^="mailto:"], a[aria-label*="Email" i]'))
            for tag in author_tags
        ]
        star_flags = [
            any('*' in s.get_text() or '∗' in s.get_text() for s in tag.find_all('sup'))
            for tag in author_tags
        ]
        if any(cor_link_flags):
            corr_flags = cor_link_flags
        elif any(email_flags) and sum(email_flags) < len(author_tags):
            corr_flags = email_flags
        elif any(star_flags) and sum(star_flags) < len(author_tags):
            corr_flags = star_flags
        else:
            corr_flags = [False] * len(author_tags)

        authors = []
        for tag, is_corresponding in zip(author_tags, corr_flags):
            given_el = tag.select_one('span[property=givenName]')
            family_el = tag.select_one('span[property=familyName]')
            if given_el is None or family_el is None:
                continue
            name = f'{given_el.text} {family_el.text}'
            affiliations_tags = tag.select('div[property=affiliation], div[property=organization]')
            affiliations = []
            bio_re = re.compile(rf"^{re.escape(squash(name))}\s+(?:is|was)\b", re.I)
            for aff_tag in affiliations_tags:
                aff_text = squash(aff_tag.get_text(" "))
                if not aff_text or _NOT_AFF_CREDIT.match(aff_text) or bio_re.match(aff_text):
                    continue
                affiliations.append(aff_text)
            authors.append(
                AuthorAffiliations(name=name, is_corresponding=is_corresponding,
                                   affiliations=affiliations))
        return authors

    def parse_abstract(self):
        abstract_tag = self.soup.select_one('section#abstract div')
        return abstract_tag.text if abstract_tag else None

    def parse(self):
        return {"authors": self.parse_authors(),
                "abstract": self.parse_abstract()}

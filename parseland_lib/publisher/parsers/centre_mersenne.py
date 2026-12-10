import copy
import re

from parseland_lib import soup_index as _sx
from parseland_lib.elements import AuthorAffiliations
from parseland_lib.not_abstract import is_not_abstract
from parseland_lib.publisher.parsers.generic import GenericPublisherParser
from parseland_lib.publisher.parsers.parser import PublisherParser, _text_under_label, _trim_article_tail
from parseland_lib.publisher.parsers.utils import squash


_SUPPLEMENT_NOTE = re.compile(
    r'(supplementary (materials?|data|information)|supporting information|compl[ée]ments?|'
    r'(mat[ée]riels?|donn[ée]es) suppl[ée]mentaires?)'
    r'\s*:', re.I)


# Centre Mersenne's article platform ("ptf"): its own journals (aif, alco, jep, jtnb ...), the Comptes Rendus of the
# Académie des sciences and Peer Community Journal (oxjob #3136). The byline links each author to the printed
# addresses by id (<a class="author_link">Name<span href="#aff_2"></span></a>) and the addresses sit in the byline's own
# div.affiliation-authors (<span id="aff_2"><sup>2</sup>Department ..., Tilburg, The Netherlands</span>). The page has no
# citation_author_institution metas, so the generic parser read every author with no address.
# Claims only an article page: one byline with author links, a citation_doi meta and the platform's /static/ptf/ assets.
class CentreMersenne(PublisherParser):
    parser_name = "centre_mersenne"

    @staticmethod
    def _author_links(byline):
        # the superscript links back to the address list are author_link anchors too, with href="#affiliation"
        return [a for a in byline.select('a.author_link')
                if not re.match(r'(#|mailto:|https?://(www\.)?orcid\.org)', (a.get('href') or '').strip())]

    def _byline(self):
        bylines = [b for b in self.soup.select('div.article-author') if self._author_links(b)]
        # one article: a listing (an issue's table of contents) has a byline per article
        return bylines[0] if len(bylines) == 1 else None

    def is_publisher_specific_parser(self):
        return (self._byline() is not None
                and bool(self.soup.select_one('meta[name="citation_doi"]'))
                and bool(self.soup.select_one(
                    'link[href*="/static/ptf/"], script[src*="/static/ptf/"], img[src*="/static/ptf/"]')))

    def authors_found(self):
        # only on the platform: elsewhere an 'article-author' block is someone else's markup
        return self.is_publisher_specific_parser()

    @staticmethod
    def _addresses(byline):
        # the byline's own address list only: ids like aff_1 mean nothing outside it
        block = byline.select_one('div.affiliation-authors')
        addresses = {}
        if block is None:
            return addresses
        for span in block.select('span[id^="aff_"]'):
            span = copy.copy(span)  # a detached copy: the page the other readers see stays as it is
            first = next((c for c in span.children if not (isinstance(c, str) and not c.strip())), None)
            if getattr(first, 'name', None) == 'sup' and re.fullmatch(r'\W*\d+\W*', first.get_text()):
                first.extract()  # the leading number only: 'Paris 5<sup>e</sup>' keeps its ordinal
            for br in span.select('br'):
                br.replace_with(' ')
            text = ' '.join(span.get_text('').split())
            if not text:
                continue
            if span['id'] in addresses and addresses[span['id']] != text:
                return {}  # one id, two addresses: no way to tell which one an author means
            addresses[span['id']] = text
        return addresses

    @staticmethod
    def _is_mark(tag):
        # the corresponding author's icon, titled 'Corresponding author' in every template seen: <i class="bi-person-fill">
        # on current pages, <span class="glyphicon-user"> or <i class="bi-envelope-fill"> on pages stored before the
        # template changed (older Peer Community Journal pages: main's generic reader flagged that author from the page's
        # 'Corresponding author(s):' line, so a parser that missed the icon lost them). The byline's other icons (home,
        # caret, hash) carry no title. An icon never holds a link: a titled span around an author's link is no mark.
        if tag.find('a') is not None:
            return False
        title = ' '.join((tag.get('title') or '').split()).lower()
        return (tag.name == 'i' and 'bi-person-fill' in (tag.get('class') or [])) or (
            tag.name in ('i', 'span') and title in ('corresponding author', 'auteur correspondant'))

    @staticmethod
    def _name(link):
        link = copy.copy(link)
        for tag in link.select('span[href^="#aff_"], sup'):
            tag.decompose()
        return ' '.join(link.get_text(' ').split())

    def parse_authors(self):
        byline = self._byline()
        if byline is None:
            return []
        addresses = self._addresses(byline)
        links = self._author_links(byline)
        authors = []
        for link in links:
            affiliations = []
            for ref in link.select('span[href^="#aff_"]'):
                text = addresses.get(ref['href'][1:])
                if text and text not in affiliations:
                    affiliations.append(text)
            authors.append(AuthorAffiliations(name=self._name(link), affiliations=affiliations))
        if any(not a.name for a in authors):
            return []  # a seat with no name can't be paired with the record's author: the generic parser reads the page
        # the corresponding author: a person icon after the name ('Auteur correspondant'), in the name list itself. The
        # address list and the legend under it ('<icon> Corresponding author', Peer Community Journal) hold icons too:
        # not marks. A page with no mark says nothing about who corresponds, so the flags stay None.
        position = {id(link): i for i, link in enumerate(links)}  # by identity: bs4 tags compare equal by content
        current = -1
        flags = [False] * len(authors)
        not_byline = ['affiliation-authors', 'collapse', 'contrib-legend-item']
        for tag in byline.find_all(['a', 'i', 'span']):
            if tag.find_parent('p') or tag.find_parent(class_=not_byline) or set(tag.get('class') or []) & set(not_byline):
                continue
            if id(tag) in position:
                current = position[id(tag)]
            elif self._is_mark(tag) and current >= 0:
                flags[current] = True
        if any(flags):
            for author, flag in zip(authors, flags):
                author.is_corresponding = flag
        return authors

    @staticmethod
    def _without_supplement_note(block):
        # a detached copy, cut at the note on supplementary files and its file list ('Supplementary Materials: ...',
        # 'Compléments : ...'), which Comptes Rendus pages print inside the abstract block or tab
        block = copy.copy(block)
        for p in block.find_all('p', recursive=False):
            if _SUPPLEMENT_NOTE.match(squash(p.get_text(' '))):
                for tail in [p, *p.next_siblings]:  # bare text after the note too, not only tags
                    tail.extract()
                break
        return block

    @staticmethod
    def _usable(text):
        # the heading reader's length bounds: one page's abstract field holds only a name, 'D. Beltita'
        return 100 <= len(text) <= 10_000 and not is_not_abstract(text)

    def _printed_abstract(self):
        # Current templates print each language version in a tab: div.tab-content > div.tab-pane#abstract-en,
        # #abstract-fr (under a 'Résumés' title on Comptes Rendus pages). The page has no abstract meta and 'Résumés'
        # is no heading the generic readers know, so a fresh copy of a page whose older stored copy gave an abstract
        # lost it (oxjob #3136). Several usable versions: the English one, else the first.
        # shortcut: Mersenne only; when another publisher prints tab-pane#abstract-xx language tabs, move this half into
        # parser.py as a shared reader and check it against the gold corpus.
        tabs = _sx.select(self.soup, 'div.tab-content > div.tab-pane[id^="abstract-"]')
        if tabs:
            if len({id(tab.parent) for tab in tabs}) > 1:
                return None  # tabs in two places: not only this article's
            versions = {}
            for tab in tabs:
                lang = tab['id'].removeprefix('abstract-')
                if not re.fullmatch(r'[a-z]{2,3}', lang):
                    continue
                tab = self._without_supplement_note(tab)
                text = squash(tab.get_text(' '))
                if not text:
                    continue
                for bold in tab.find_all(['strong', 'b']):  # the detached copy: nothing else reads it
                    bold.extract()
                if not re.search(r'\w', tab.get_text(' ')):
                    continue  # a translated title alone (bold, perhaps with punctuation after it)
                if versions.setdefault(lang, text) != text:
                    return None  # one language, two texts
            usable = [(lang, text) for lang, text in versions.items() if self._usable(text)]
            # never the block below: it holds these same tabs
            return next((text for lang, text in usable if lang == 'en'), usable[0][1] if usable else None)
        # One version: the text under the block's 'Résumé' title, read as the generic heading reader reads it, minus the
        # supplementary-files note (the heading reader turns the whole down for it).
        block = _sx.select_one(self.soup, 'div#abstract-html')
        if block is None:
            return None
        block = self._without_supplement_note(block)
        title = block.select_one('p.panel-title')  # after the cut: a title that is itself the note is gone
        if title is None:
            return None
        text = _trim_article_tail(_text_under_label(title, block) or '')
        return text if self._usable(text) else None

    def parse(self):
        # the generic parser's abstract (an abstract meta tag) where the page has one, else the one it prints
        authors = self.parse_authors()
        abstract = GenericPublisherParser(self.soup).parse().get("abstract") or self._printed_abstract()
        return {"authors": authors, "abstract": abstract}

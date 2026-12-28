from parseland_lib import soup_index as _sx
import re

from bs4 import NavigableString, Tag

from parseland_lib.elements import Affiliation, AuthorAffiliations, Author
from parseland_lib.publisher.parsers.parser import PublisherParser
from parseland_lib.publisher.parsers.utils import EMAIL_RE

# APS's contrib notes: "*Corresponding author: x@y", "*Contact author: x@y", or in the older style only that author's
# e-mail ("*x@y"; gold v1.3 physrevlett.108.183001) (oxjob #2146).
CORRESPONDING_NOTE_RE = re.compile(r"(?:corresponding|contact)\s+author|correspondence", re.I)
NOT_CORRESPONDING_NOTE_RE = re.compile(r"present address|permanent address|also at|deceased|contributed equally", re.I)
APS_AUTHOR_LINK = 'a[href*="/search/field/author/"]'


def _byline_marks(author_link):
    """The symbols in the <sup> right after one byline name (ORCID icons may sit between); stops at the next name."""
    symbols = set()
    for sib in author_link.next_siblings:
        if isinstance(sib, NavigableString):
            if sib.strip():
                break
            continue
        if not isinstance(sib, Tag):
            continue
        if sib.name == "sup":
            symbols |= {s for s in re.split(r"[,\s]+", sib.get_text()) if s}
        elif sib.name == "a" and not sib.get_text(strip=True):
            continue  # ORCID icon link
        else:
            break
    return symbols


def aps_abstract(soup):
    """The abstract APS keeps in its description meta tags, on journals.aps.org pages (oxjob #2146).

    No publisher parser claims APS's newer template, and older pages with no affiliation list lose the dispatch, so
    the generic parser wins those pages; since 9c1dc07 (25 Aug) it skips description / og:description (repository
    site blurbs), which on APS hold the article's abstract. parse_page fills from here only when the winner left none.
    """
    parser = APS(soup)
    if not parser.domain_in_meta_og_url("journals.aps.org"):
        return None
    return parser.parse_abstract_meta_tags()


def aps_corresponding_names(soup):
    """Byline names APS marks as corresponding authors, from the notes under the affiliations (oxjob #2146).

    A note saying "Corresponding author" / "Contact author" wins; without one, e-mail-only notes mark their authors,
    unless every author has one (an e-mail shown for every author is no mark, gold rule #1791 label-v1). parse_page
    calls this before the parsers run (APS._group_affiliations edits the soup) and fills the flag by name only when the
    winning parser marked no one: on pages with no affiliation list the APS parser loses the dispatch.
    """
    notes = _sx.select(soup, "ul.contrib-notes")
    if not notes:
        return []
    box = _sx.select_one(soup, "section.article.authors") or notes[0].find_parent(["details", "section"])
    if box is None:
        return []
    phrase, email = set(), set()
    for li in _sx.select(box, "ul.contrib-notes li"):
        sup = _sx.find(li, "sup")
        symbol = sup.get_text(strip=True) if sup else ""
        if not symbol:
            continue
        text = li.get_text(" ", strip=True)
        if CORRESPONDING_NOTE_RE.search(text):
            phrase.add(symbol)
        elif EMAIL_RE.search(text) and not NOT_CORRESPONDING_NOTE_RE.search(text):
            email.add(symbol)
    if not (phrase or email):
        return []
    # the 2024 template prints the byline just before the <details> block that holds the notes
    for _ in range(3):
        if box.select_one(APS_AUTHOR_LINK) is not None or box.parent is None:
            break
        box = box.parent
    byline = [(a.get_text(" ", strip=True), _byline_marks(a)) for a in box.select(APS_AUTHOR_LINK)]
    byline = [(name, marks) for name, marks in byline if name]
    wanted = phrase or email
    names = [name for name, marks in byline if marks & wanted]
    if not phrase and len(names) == len(byline):
        return []
    return names


def aps_notes_mark_no_one(soup):
    """True when APS's notes give every byline author an e-mail address and none says "Corresponding author" /
    "Contact author": the page marks no one (gold rule #1791)."""
    notes = soup.select("ul.contrib-notes")
    if not notes or aps_corresponding_names(soup):
        return False
    box = soup.select_one("section.article.authors") or notes[0].find_parent(["details", "section"])
    if box is None:
        return False
    email = set()
    for li in box.select("ul.contrib-notes li"):
        sup = li.find("sup")
        symbol = sup.get_text(strip=True) if sup else ""
        text = li.get_text(" ", strip=True)
        if symbol and CORRESPONDING_NOTE_RE.search(text):
            return False
        if symbol and EMAIL_RE.search(text) and not NOT_CORRESPONDING_NOTE_RE.search(text):
            email.add(symbol)
    for _ in range(3):
        if box.select_one(APS_AUTHOR_LINK) is not None or box.parent is None:
            break
        box = box.parent
    byline = [_byline_marks(a) for a in box.select(APS_AUTHOR_LINK) if a.get_text(strip=True)]
    return len(byline) > 1 and bool(email) and all(marks & email for marks in byline)


class APS(PublisherParser):
    parser_name = "aps"

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url(
            "journals.aps.org") or self.domain_in_meta_og_url(
            'journals.physiology.org')

    def authors_found(self):
        return bool(_sx.select(self.soup, 
            'ul[title="list of authors"]')) or _sx.select(self.soup, 
            'section.article.authors p')

    def parse_authors_1(self):
        authors = []
        author_tags = _sx.select(self.soup, 
            'ul[title="list of authors"] + div [class*=accordion-tabbed__tab]')
        for author_tag in author_tags:
            name = _sx.select_one(author_tag, 'a.author-name').text
            is_corresponding = bool(_sx.select(author_tag, 'i.icon-Email'))
            affs_tag = _sx.select_one(author_tag, '.author-info')
            _sx.select_one(affs_tag, '.bottom-info').decompose()
            affiliations = [tag.text for tag in _sx.find_all(affs_tag, 'p') if
                            len(tag.text) > 3]
            authors.append({'name': name, 'affiliations': affiliations,
                            'is_corresponding': is_corresponding})
        return authors

    @staticmethod
    def _group_affiliations(affs_tag):
        affs = []
        for aff in _sx.select(affs_tag, 'li'):
            sup = _sx.find(aff, 'sup')
            _id = sup.text.strip() if sup else ''
            if sup:
                sup.decompose()
            affs.append(Affiliation(organization=aff.text.strip(), aff_id=_id or None))
        return affs

    def _author_groups(self):
        """[(name links, affiliation list or None), ...] in page order (oxjob #4185).

        APS prints older papers as one group per institution: names, their list, the next names, their list. Newer
        papers are one group with numbered affiliations. The notes list (ul.contrib-notes) is no affiliation list.
        """
        groups = []
        for tag in _sx.select(self.soup, 'section.article.authors p a, section.article.authors ul:not(.contrib-notes)'):
            if tag.name == 'ul':
                if groups and groups[-1][1] is None:
                    groups[-1][1] = tag
            elif groups and groups[-1][1] is None:
                groups[-1][0].append(tag)
            else:
                groups.append([[tag], None])
        return groups

    def parse_authors_2(self):
        authors = []
        for author_tags, affs_tag in self._author_groups():
            affs = self._group_affiliations(affs_tag) if affs_tag else []
            numbered = any(aff.aff_id for aff in affs)  # if not, a <sup> after a name is only a note mark ("*")
            group = []
            for author_tag in author_tags:
                author = Author(name=author_tag.text.strip(), aff_ids=[])
                if numbered and (sup := author_tag.find_next_sibling('sup')):
                    author.aff_ids = sup.text.strip().split(',')
                group.append(author)
            authors += self.merge_authors_affiliations(authors=group, affiliations=affs)
        return authors

    def parse(self):
        return {
            "authors": self.parse_authors_1() or self.parse_authors_2(),
            "abstract": self.parse_abstract_meta_tags(),
        }

    test_cases = [
        {
            "doi": "10.1103/physreve.99.032306",
            "result": {
                "authors": [
                    {
                        "name": "Pedro H. T. Schimit",
                        "affiliations": [
                            "Informatics and Knowledge Management Graduate Program, Universidade Nove de Julho, Rua Vergueiro, 235/249, CEP 01504-000, São Paulo, São Paulo, Brazil"
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Karan Pattni",
                        "affiliations": [
                            "Department of Mathematical Sciences, University of Liverpool, Mathematical Sciences Building, Liverpool L69 7ZL, United Kingdom"
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Mark Broom",
                        "affiliations": [
                            "Department of Mathematics, City, University of London, Northampton Square, London EC1V 0HB, United Kingdom"
                        ],
                        "is_corresponding": None,
                    },
                ],
                "abstract": "The modeling of evolution in structured populations has been significantly advanced by evolutionary graph theory, which incorporates pairwise relationships between individuals on a network. More recently, a new framework has been developed to allow for multiplayer interactions of variable size in more flexible and potentially changing population structures. While the theory within this framework has been developed and simple structures considered, there has been no systematic consideration of a large range of different population structures, which is the subject of this paper. We consider a large range of underlying graphical structures for the territorial raider model, the most commonly used model in the new structure, and consider a variety of important properties of our structures with the aim of finding factors that determine the fixation probability of mutants. We find that the graphical temperature and the average group size, as previously defined, are strong predictors of fixation probability, while all other properties considered are poor predictors, although the clustering coefficient is a useful secondary predictor when combined with either temperature or group size. The relationship between temperature or average group size and fixation probability is sometimes, however, nonmonotonic, with a directional reverse occurring around the temperature associated with what we term ``completely mixed'' populations in the case of the hawk-dove game, but not the public goods game.",
            },
        },
        {
            "doi": "10.1103/physrevb.103.235137",
            "result": {
                "authors": [
                    {
                        "name": "Christoph Schönle",
                        "affiliations": [
                            "Institut für Theoretische Physik, Georg-August-Universität Göttingen, D-37077 Göttingen, Germany"
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "David Jansen",
                        "affiliations": [
                            "Institut für Theoretische Physik, Georg-August-Universität Göttingen, D-37077 Göttingen, Germany"
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Fabian Heidrich-Meisner",
                        "affiliations": [
                            "Institut für Theoretische Physik, Georg-August-Universität Göttingen, D-37077 Göttingen, Germany"
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Lev Vidmar",
                        "affiliations": [
                            "Department of Theoretical Physics, J. Stefan Institute, SI-1000 Ljubljana, Slovenia",
                            "Department of Physics, Faculty of Mathematics and Physics, University of Ljubljana, SI-1000 Ljubljana, Slovenia",
                        ],
                        "is_corresponding": None,
                    },
                ],
                "abstract": "Matrix elements of observables in eigenstates of generic Hamiltonians are described by the Srednicki ansatz within the eigenstate thermalization hypothesis (ETH). We study a quantum chaotic spin-fermion model in a one-dimensional lattice, which consists of a spin-1/2 XX chain coupled to a single itinerant fermion. In our study, we focus on translationally invariant observables including the charge and energy current, thereby also connecting the ETH with transport properties. Considering observables with a Hilbert-Schmidt norm of one, we first perform a comprehensive analysis of ETH in the model taking into account latest developments. A particular emphasis is on the analysis of the structure of the offdiagonal matrix elements $|\\ensuremath{\\langle}\\ensuremath{\\alpha}|\\stackrel{\\ifmmode \\hat{}\\else \\^{}\\fi{}}{O}{|\\ensuremath{\\beta}\\ensuremath{\\rangle}|}^{2}$ in the limit of small eigenstate energy differences $\\ensuremath{\\omega}={E}_{\\ensuremath{\\beta}}\\ensuremath{-}{E}_{\\ensuremath{\\alpha}}$. Removing the dominant exponential suppression of $|\\ensuremath{\\langle}\\ensuremath{\\alpha}|\\stackrel{\\ifmmode \\hat{}\\else \\^{}\\fi{}}{O}{|\\ensuremath{\\beta}\\ensuremath{\\rangle}|}^{2}$, we find that (1) the current matrix elements exhibit a system-size dependence that is different from other observables under investigation and (2) matrix elements of several other observables exhibit a Drude-like structure with a Lorentzian frequency dependence. We then show how this information can be extracted from the autocorrelation functions as well. Finally, our study is complemented by a numerical analysis of the fluctuation-dissipation relation for eigenstates in the bulk of the spectrum. We identify the regime of $\\ensuremath{\\omega}$ in which the well-known fluctuation-dissipation relation is valid with high accuracy for finite systems.",
            },
        },
        {
            "doi": "10.1103/physrevd.103.029901",
            "result": {
                "authors": [
                    {
                        "name": "Josipa Majstorović",
                        "affiliations": [],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Séverine Rosat",
                        "affiliations": [],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Yves Rogister",
                        "affiliations": [],
                        "is_corresponding": None,
                    },
                ],
                "abstract": None,
            },
        },
    ]

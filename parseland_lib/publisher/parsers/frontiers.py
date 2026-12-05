from parseland_lib import soup_index as _sx
import re

from parseland_lib.elements import Author, Affiliation
from parseland_lib.publisher.parsers.parser import PublisherParser


def frontiers_corresponding_names(soup):
    """Names an old-template Frontiers page (``div.authors``) marks as corresponding, in byline order ([] if none).

    The old byline puts the '*' as plain text after the name ("<a><img/>Kati Sarnola</a>*,", "Ping Yan* and",
    "<a>Michiel van Elk</a><sup>1</sup>*"), not inside the <sup> Frontiers.get_authors reads, and pages without
    profile images give that parser no authors at all, so the meta-tag parser wins with no flag (oxjob #1805). From
    ~2016 the abstract footer repeats it ("*Correspondence: Kati Sarnola, kati.sarnola@kela.fi; ..."): that note is
    the fallback when the byline marks no one. Only on Frontiers-platform pages (an og:url holding a 10.3389 DOI:
    frontiersin.org and partners such as ssph-journal.org).
    """
    if not any("/10.3389/" in (m.get("content") or "") for m in _sx.find_all(soup, "meta", attrs={"property": "og:url"})):
        return []
    byline = _sx.find(soup, "div", class_="authors")
    names = _starred_byline_names(byline) if byline is not None else []
    return names or _correspondence_note_names(soup)


def _starred_byline_names(byline):
    names, buf, last, prev_owner = [], "", None, None

    def finish():
        nonlocal buf, last
        if buf.strip(" ,; "):
            last = re.sub(r"\s+", " ", buf).strip(" ,; ")
        buf = ""

    for s in _sx.find_all(byline, string=True):
        if s.find_parent("sup") is not None:
            finish()  # a <sup> ends the name before it
            if "*" in s and last and last not in names:
                names.append(last)
            continue
        # each linked name / author-wrapper span is its own name, even with no separator between them
        owner = s.find_parent(["a", "span"])
        if owner is not prev_owner:
            finish()
        prev_owner = owner
        for tok in re.split(r"(\*|,|;|\band\b)", s):
            if tok == "*":
                finish()
                if last and last not in names:
                    names.append(last)
            elif tok in (",", ";", "and"):
                finish()
            else:
                buf += tok
    return names


def _correspondence_note_names(soup):
    for p in _sx.find_all(soup, "p"):
        label = _sx.find(p, "span")
        if label is None or "*" not in label.get_text() or "orrespondence" not in p.get_text():
            continue
        # the note's own text, without the e-mail links (mailto or base64 "encmail")
        text = " ".join(t for t in _sx.find_all(p, string=True) if t.find_parent("a") is None)
        text = re.sub(r"\s+", " ", text)
        m = re.search(r"Correspondence:?\s*(.*)$", text)
        if not m:
            continue
        names = []
        for entry in m.group(1).split(";"):
            entry = re.sub(r"\S+@\S+", "", entry)  # a plain-text e-mail
            name = entry.split(",")[0].strip(" .;:")
            if name:
                names.append(name)
        return names
    return []


# The ASP.NET repeater that prints a Frontiers conference abstract's byline: every author is one of its links.
_CONF_AUTHOR_ID = "ucAbstractDetails_rptAuthors"
# What may stand between two byline names besides their <sup> marks: separators, an "and", a '*'.
_BYLINE_GLUE = re.compile(r"(?:\band\b|[\s,;*†‡§])*")
# A line that starts the reference list some authors paste under a conference abstract: the heading alone, or the
# heading with a colon or the first numbered entry run on ("References:[1] Kidoaki S ...").
_REFS_HEADING = re.compile(r"(?:references?|bibliography|literature cited)\s*(?::|$|\[\d|\d+\.\s)", re.I)
# A keywords line ("Key words: Callinectes sapidus, ...") and the author's own "Abstract" heading over the text (#2239).
_KEYWORDS_LINE = re.compile(r"key\s*-?\s*words?\s*:", re.I)
_ABSTRACT_HEADING = re.compile(r"abstract\s*:?", re.I)


def _fold(text):
    """Words only, lower case: a title and its repeat in the abstract box differ in spacing and end punctuation."""
    return re.sub(r"\W+", " ", text).strip().lower()


def _words(text):
    """Letters and digits only, lower case: the same text however its markup spaced it."""
    return re.sub(r"\W+", "", text).lower()


class Frontiers(PublisherParser):
    parser_name = "frontiers"

    def _head_meta(self):
        """og:url and og:site_name contents from <head> only, cached (oxjob #2289).

        Every parser's claim runs on every DOI page (#2239). The old claim searched the whole tree for div.authors
        and every h1 on all of them: 2.95 ms a page on 300 other templates' pages, up to 107 ms on big ones. <head>
        holds a few dozen tags. The first og:url there is the one domain_in_meta_og_url read on every stored
        Frontiers page; a page with no <head> is not a Frontiers page.
        """
        meta = self.__dict__.get("_meta")
        if meta is None:
            head, url, site = _sx.child(self.soup, "head"), None, None
            if head is not None:
                tag = _sx.find(head, "meta", property="og:url") or _sx.find(head, "meta", attrs={"name": "og:url"})
                url = tag.get("content") if tag is not None else None
                tag = _sx.find(head, "meta", property="og:site_name")
                site = tag.get("content") if tag is not None else None
            meta = self._meta = (url or "", (site or "").strip())
        return meta

    def _platform_page(self):
        """A page of the Frontiers article platform: og:url on frontiersin.org, or a partner's holding a 10.3389 DOI
        (ssph-journal.org, frontierspartnerships.org), whose pages this parser reads without claiming them."""
        url = self._head_meta()[0]
        return "frontiersin.org" in url or "10.3389/" in url

    def is_publisher_specific_parser(self):
        return "frontiersin.org" in self._head_meta()[0] or self._conference_byline() is not None

    def authors_found(self):
        if self._platform_page():
            return bool(self._old_template() or self._v4_people_list())
        return self._conference_byline() is not None

    def parse(self):
        conf = None if self._platform_page() else self._conference_byline()
        if conf is not None:
            box = conf.parent
            authors = self.get_conference_authors(conf)
            affiliations = self.get_affiliations(box)
            abstract = self.get_conference_abstract(box)
        else:
            if self._old_template():
                authors = self.get_authors()
                affiliations = self.get_affiliations()
            else:
                authors, affiliations = self.get_v4()
            abstract = self.parse_abstract_meta_tags()
            # the V4 article prints its abstract first in the article body; when the meta tags hold another wording
            # (an earlier version's), the printed one is the article's
            printed = self._v4_printed_abstract()
            if printed and _words(printed) != _words(abstract or ""):
                abstract = printed
        authors_affiliations = self.merge_authors_affiliations(authors, affiliations)
        return {
            "authors": authors_affiliations,
            "abstract": abstract,
        }

    def _journal_abstract_text(self):
        """The older full-text template's abstract: the plain paragraphs of div.JournalAbstract (after its byline
        and affiliation notes)."""
        box = self.soup.select_one("div.JournalFullText > div.JournalAbstract")
        if box is None:
            return None
        paras = [re.sub(r"\s+", " ", p.get_text("")).strip() for p in box.find_all("p", recursive=False)]
        text = " ".join(p for p in paras if p)
        return text if len(text) >= 100 else None

    def _v4_printed_abstract(self):
        box = self.soup.select_one("div.ArticleContent > div#h1")
        heading = box.find("h2") if box is not None else None
        if heading is None or not re.match(r"abstract\b", heading.get_text(" ", strip=True), re.I):
            return None
        paras = [re.sub(r"\s+", " ", p.get_text("")).strip() for p in box.find_all("p", recursive=False)]
        text = " ".join(p for p in paras if p)
        return text if len(text) >= 100 else None

    def _conference_byline(self):
        """The byline of a Frontiers conference abstract (10.3389/conf.*, the Frontiers Events pages), or None.

        Those pages leave og:url empty, so the og:url claim never took them, and their linked names carry no profile
        image, so get_authors read no one; no meta tags name the authors either. Nobody read their affiliations or
        corresponding marks, and their only description tag is the Frontiers Events blurb (oxjob #2289). Only pages
        whose og:site_name is "Frontiers" are searched, and only bylines made of the abstract repeater's links:
        text names outside them would be dropped, so such a page is not claimed.
        """
        if "_conf" not in self.__dict__:
            conf = None
            url, site = self._head_meta()
            if not url and site == "Frontiers":
                box = _sx.find(self.soup, "div", class_="JournalAbstract")
                byline = _sx.find(box, "div", class_="authors") if box is not None else None
                if byline is not None and any(_CONF_AUTHOR_ID in (a.get("id") or "") for a in _sx.find_all(byline, "a")):
                    loose = "".join(t for t in _sx.find_all(byline, string=True) if t.find_parent(["a", "sup"]) is None)
                    if _BYLINE_GLUE.fullmatch(loose):
                        conf = byline
            self._conf = conf
        return self._conf

    def get_conference_authors(self, byline):
        """Each link of a conference abstract's byline, with the affiliation numbers and '*' after it.

        The '*' counts only when the page explains it ("* Correspondence: ..."): a bare mark is no corresponding
        author by the labelling rubric.
        """
        note = _sx.find(self.soup, "p", id=re.compile("_pCorrespondence$"))  # in the article-info block below the abstract
        explained = note is not None and "*" in note.get_text() and "orrespondence" in note.get_text()
        authors = []
        for a in _sx.find_all(byline, "a"):
            name = re.sub(r"\s+", " ", a.get_text(" ")).strip(" ,")
            if not name:
                continue
            marks, node = [], a.next_sibling
            while node is not None and getattr(node, "name", None) != "a":
                marks.append(node)
                node = node.next_sibling
            sups = [m.get_text() for m in marks if getattr(m, "name", None) == "sup"]
            starred = any("*" in (m.get_text() if hasattr(m, "get_text") else str(m)) for m in marks)
            authors.append(Author(name=name, aff_ids=self.format_ids(",".join(sups)),
                                  is_corresponding=explained and starred))
        return authors

    @staticmethod
    def get_conference_abstract(box):
        """The abstract's text under the byline, one line per printed line (its section labels stay).

        Authors fill the abstract box themselves: some open it with the title again and some close it with their
        reference list, neither of which is abstract. A first line repeating the page's h1 is dropped, and the text
        stops at a line opening with a references heading ("References", "References:[1] ...") (oxjob #2289).
        """
        span = _sx.find(box, "span", id=re.compile("_litAbstract$"))
        if span is None:
            return None
        lines = [re.sub(r"\s+", " ", line).strip() for line in span.get_text().splitlines()]
        lines = [line for line in lines if line]
        for i, line in enumerate(lines):
            if _REFS_HEADING.match(line):
                lines = lines[:i]
                break
        h1 = _sx.find(box, "h1")
        if lines and h1 is not None and _fold(lines[0]) == _fold(h1.get_text()):
            lines = lines[1:]
        # Some paste a whole short paper: "Abstract", its paragraph, "Key words: ...", "Introducción", the methods ...
        # The heading is no abstract and the abstract ends at the keywords line (10.3389/conf.fmars.2019.08.00117).
        if lines and _ABSTRACT_HEADING.fullmatch(lines[0]):
            lines = lines[1:]
        for i, line in enumerate(lines[1:], start=1):
            if _KEYWORDS_LINE.match(line):
                lines = lines[:i]
                break
        return "\n".join(lines) or None

    def get_authors(self):
        authors = []
        author_soup = _sx.find(self.soup, "div", class_="authors")
        author_soup = _sx.find_all(author_soup, "img", class_="pr5")
        for author in author_soup:
            # set name
            name_soup = author.next_sibling
            name = name_soup.text

            # set aff_ids
            aff_id_soup = name_soup.next_element
            is_corresponding = False
            if aff_id_soup.name == "sup":
                aff_ids = aff_id_soup.text
                if "*" in aff_ids:
                    is_corresponding = True
                # sometimes corresponding in additional <sup> element
                if second_sup := aff_id_soup.next_sibling:
                    if "*" in second_sup.text:
                        is_corresponding = True

            else:
                aff_ids = None

            aff_ids = self.format_ids(aff_ids) if aff_ids else []

            authors.append(
                Author(name=name, aff_ids=aff_ids, is_corresponding=is_corresponding)
            )
        return authors

    def _v4_people_list(self):
        """The author list of Frontiers' current article template (``ArticleDetailsV4``), or None.

        It is the first ``div.PeopleList`` after the article title; editors and reviewers come in later lists.
        """
        if not hasattr(self, "_v4"):  # authors_found runs on every page of every publisher: look once
            # one pass over h1 tags is much cheaper than a CSS [class*=] select across the whole page
            title = next((h for h in _sx.find_all(self.soup, "h1") if "ArticleDetails" in " ".join(h.get("class") or ())),
                         None)
            people = title.find_next("div", class_="PeopleList") if title else None
            self._v4 = people if people is not None and _sx.select_one(people, "p.PeopleListItem__name") else None
        return self._v4

    def _old_template(self):
        if not hasattr(self, "_old"):
            self._old = _sx.find(self.soup, "div", class_="authors")
        return self._old

    def get_v4(self):
        """Authors and affiliations from the ``ArticleDetailsV4`` byline (oxjob #1805).

        Each name carries ``<sup>`` affiliation numbers and a ``<sup>*</sup>`` for a corresponding author; the
        ``AffiliationList`` inside the same block numbers its entries "1. ...". Without this the meta-tag parser won
        these pages: no corresponding authors on ~1 in 5 and shortened affiliations (meta tags hold only the first
        unit and the country).
        """
        people = self._v4_people_list()
        authors = []
        for tag in _sx.select(people, "p.PeopleListItem__name"):
            # read without mutating: every parser shares this soup
            sups = [s.get_text("", strip=True) for s in _sx.find_all(tag, "sup")]
            name = " ".join(t for t in _sx.find_all(tag, string=True) if t.find_parent("sup") is None)
            name = re.sub(r"\s+", " ", name).strip(" ,")
            if not name:
                continue
            aff_ids = self.format_ids(",".join(sups))
            authors.append(Author(name=name, aff_ids=aff_ids, is_corresponding=any("*" in s for s in sups)))
        affiliations = []
        aff_list = _sx.find(people, "div", class_="AffiliationList")
        for item in _sx.select(aff_list, ".AffiliationList__name") if aff_list else []:
            text = re.sub(r"\s+", " ", item.get_text(" ", strip=True))
            m = re.match(r"^(\d+)\.\s*(.*)$", text)
            if m:
                affiliations.append(Affiliation(aff_id=int(m.group(1)), organization=m.group(2)))
            elif text:
                affiliations.append(Affiliation(aff_id=None, organization=text))
        return authors, affiliations

    def get_affiliations(self, scope=None):
        aff_soup = (scope or self.soup).find("ul", class_="notes")

        results = []
        if aff_soup:
            affiliations = _sx.find_all(aff_soup, "li")
            for aff_raw in affiliations:
                aff_id_raw = _sx.find(aff_raw, "sup")
                if aff_id_raw:
                    aff_id = aff_id_raw.text
                else:
                    aff_id = None
                aff = aff_raw.text
                if aff_id:
                    aff = re.sub(rf"^\s*{aff_id}\s*", "", aff).strip()
                if aff_id != "*" and aff_id != "†":
                    aff_id = int(aff_id) if aff_id else None
                    results.append(Affiliation(aff_id=aff_id, organization=aff))
        return results

    @staticmethod
    def format_ids(ids):
        ids_cleaned = re.sub(
            "[^0-9^,]", "", ids
        )  # remove anything that is not a number or comma
        ids_split = ids_cleaned.split(",")
        aff_ids = []
        for aff_id in ids_split:
            if aff_id:
                aff_ids.append(int(aff_id))
        return aff_ids

    test_cases = [
        {
            "doi": "10.3389/fevo.2021.635552",
            "result": {
                "authors": [
                    {
                        "name": "Kohei Oguchi",
                        "affiliations": [
                            "Misaki Marine Biological Station, School of Science, The University of Tokyo, Miura, Japan",
                            "National Institute of Advanced Industrial Science and Technology, Tsukuba, Japan",
                        ],
                        "is_corresponding": True,
                    },
                    {
                        "name": "Kiyoto Maekawa",
                        "affiliations": [
                            "Faculty of Science, Academic Assembly, University of Toyama, Gofuku, Japan",
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Toru Miura",
                        "affiliations": [
                            "Misaki Marine Biological Station, School of Science, The University of Tokyo, Miura, Japan"
                        ],
                        "is_corresponding": False,
                    },
                ],
                "abstract": "Eusocial insects exhibit reproductive division of labor, in which only a part of colony members differentiates into reproductives. In termite colonies, the division of labors is performed among multiple types of individuals (i.e., castes), such as reproductives, workers, and soldiers to organize their society. Caste differentiation occurs according to extrinsic factors, such as social interactions, leading to developmental modifications during postembryonic development, and consequently, the caste ratio in a colony is appropriately coordinated. In particular, when the current reproductives die or become senescent, some immature individuals molt into supplementary reproductives, also known as \u201cneotenics,\u201d that take over the reproductive task in their natal colony. Neotenics exhibit variety of larval features, such as winglessness, and thus, immature individuals are suggested to differentiate by a partial release from arrested development, particularly in the reproductive organs. These neotenic features, which have long been assumed to develop via heterochronic regulation, provide us opportunities to understand the developmental mechanisms and evolutionary origin of the novel caste. This article overviews the accumulated data on the physiological and developmental mechanisms that regulate the neotenic differentiation in termites. Furthermore, the evolutionary trajectories leading to neotenic differentiation are discussed, namely the acquisition of a regulatory mechanism that enable the partial release from a developmentally arrested state.",
            },
        },
        {
            "doi": "10.3389/fgene.2021.642759",
            "result": {
                "authors": [
                    {
                        "name": "Seungjun Ahn",
                        "affiliations": [
                            "Department of Biostatistics, University of Florida, Gainesville, FL, United States"
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Tyler Grimes",
                        "affiliations": [
                            "Department of Biostatistics, University of Florida, Gainesville, FL, United States",
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Somnath Datta",
                        "affiliations": [
                            "Department of Biostatistics, University of Florida, Gainesville, FL, United States"
                        ],
                        "is_corresponding": True,
                    },
                ],
                "abstract": "The tumor microenvironment is comprised of tumor cells, stroma cells, immune cells, blood vessels, and other associated non-cancerous cells. Gene expression measurements on tumor samples are an average over cells in the microenvironment. However, research questions often seek answers about tumor cells rather than the surrounding non-tumor tissue. Previous studies have suggested that the tumor purity (TP) – the proportion of tumor cells in a solid tumor sample – has a confounding effect on differential expression analysis of high versus low survival groups. We investigate three ways incorporating the TP information in the two statistical methods used for analyzing gene expression data, namely, differential network analysis (DNA) and differential expression analysis (DEA). Analysis 1 ignores the TP information completely, Analysis 2 uses a truncated sample by removing the low TP samples, and Analysis 3 uses TP as a covariate in the underlying statistical models. We use three gene expression data sets related to three different cancers from the Cancer Genome Atlas (TCGA) as test beds for our investigation. The networks from Analysis 2 have greater amount of differential connectivity in the two networks than that from Analysis 1 in all three cancer datasets. Similarly, Analysis 1 identified more differentially expressed genes than Analysis 2. Results of DNA and DEA using Analysis 3 were mostly consistent with those of Analysis 1 across three cancers. However, Analysis 3 identified additional cancer related genes in both DNA and DEA. Our findings suggest that using TP as a covariate in a linear model is appropriate for DEA, but a more robust model is needed for DNA. However, in the absence of ground truth, it is impossible to assess the accuracies of any of these methods. One option will be to study the statistical properties of these methods in simulated data sets which may be pursued elsewhere.",
            },
        },
        {
            "doi": "10.3389/fcvm.2021.697240",
            "result": {
                "authors": [
                    {
                        "name": "Sergey Kozhukhov",
                        "affiliations": [
                            "SI “National Scientific Center “The M.D.Strazhesko Institute of Cardiology,”” Kyiv, Ukraine"
                        ],
                        "is_corresponding": True,
                    },
                    {
                        "name": "Nataliia Dovganych",
                        "affiliations": [
                            "SI “National Scientific Center “The M.D.Strazhesko Institute of Cardiology,”” Kyiv, Ukraine",
                        ],
                        "is_corresponding": False,
                    },
                ],
                "abstract": "Aim. The collaboration of cardiologists, general practitioners (GPs), and oncologists is crucial in cancer patient management. We carried out a national-based survey - UkrNatSurv - on behalf of the Cardio-Oncology (CO) Working Group (WG) of the Ukrainian Society of Cardiology to analyze the level of knowledge in cardio-oncology. Methods. A short questionnaire was presented to specialists involved in the management of cancer patients across the country. The questionnaire was made up of 8 questions concerning referred cancer patients number, CV complications of cancer therapy, diagnostic methods to detect cardiotoxicity, drugs used for its treatment. Results. A total of 426 questionnaires of medical specialists from different regions of Ukraine were collected and analyzed; the majority of respondents were cardiologists (190), followed by GPs (177), 40 oncologists (mainly chemotherapists and hematologists), other - 19 (imaging specialists, neurologists, endocrinologists, etc.). All responders were equally involved in the management of cancer patients. However, less than half of patients have been seen before the start of cancer therapy. GPs observe the majority of patients after the end of treatment. All doctors are sufficiently aware of cancer-therapy-associated CV complications. However, the necessary diagnostic tools, mostly biomarkers, are not used widely by different specialists. The criteria for cardiotoxicity, in particular the level of reduction of the left ventricular ejection fraction (LVEF) as a marker of LV dysfunction, are not clearly understood. Specific knowledge in the management of CV complications in cancer is required. Conclusion. UkrNatSurv is the first survey in Ukraine to investigate awareness of CO care provided to cancer patients with CV diseases (CVD) or developed CV complications. Providing such surveys among doctors involved in CO is an excellent tool to investigate knowledge gaps in clinical practice. Therefore, the primary task is to develop a national educational CO program.",
            },
        },
        {
            "doi": "10.3389/frwa.2021.729592",
            "result": {
                "authors": [
                    {
                        "name": "Amol Patil",
                        "affiliations": [
                            "Institute of Geography, University of Augsburg, Augsburg, Germany"
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Benjamin Fersch",
                        "affiliations": [
                            "Institute of Meteorology and Climate Research (IMK-IFU), Karlsruhe Institute of Technology, Garmisch-Partenkirchen, Germany"
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Harrie-Jan Hendricks Franssen",
                        "affiliations": [
                            "Agrosphere (IBG-3), Forschungszentrum Jülich GmbH, Jülich, Germany"
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Harald Kunstmann",
                        "affiliations": [
                            "Institute of Geography, University of Augsburg, Augsburg, Germany",
                            "Institute of Meteorology and Climate Research (IMK-IFU), Karlsruhe Institute of Technology, Garmisch-Partenkirchen, Germany",
                        ],
                        "is_corresponding": True,
                    },
                ],
                "abstract": "Cosmic-Ray Neutron Sensing (CRNS) offers a non-invasive method for estimating soil moisture at the field scale, in our case a few tens of hectares. The current study uses the Ensemble Adjustment Kalman Filter (EAKF) to assimilate neutron counts observed at four locations within a 655 Km2 pre-alpine river catchment into the Noah-MP land surface model (LSM) to improve soil moisture simulations and to optimize model parameters. The model runs with 100 m spatial resolution and uses the EU-SoilHydroGrids soil map along with the Mualem--van Genuchten soil water retention functions. Using the state estimation (ST) and joint state--parameter estimation (STP) technique, soil moisture states and model parameters controlling infiltration and evaporation rates were optimized, respectively. The added value of assimilation was evaluated for local and regional impacts using independent root zone soil moisture observations. The results show that during the assimilation period both ST and STP significantly improved the simulated soil moisture around the neutron sensors locations with improvements of the root mean square errors between 60 % and 62 % for ST and 55 % to 66 % for STP. STP could further enhance the model performance for the validation period at assimilation locations, mainly by reducing the Bias. Nevertheless, due to a lack of convergence of calculated parameters and a shorter evaluation period, performance during the validation phase degraded at a site further away from the assimilation locations. The comparison of modeled soil moisture with field-scale spatial patterns of a dense network of CRNS observations showed that STP helped to improve the average wetness conditions (reduction of spatial Bias from -0.038 cm3 cm-3 to -0.012 cm3 cm-3 for the validation period. However, the assimilation of neutron counts from only four stations showed limited success in enhancing the field-scale soil moisture patterns.",
            },
        },
    ]

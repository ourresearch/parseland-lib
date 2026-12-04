import json
import re

from parseland_lib.publisher.parsers.parser import PublisherParser
from parseland_lib.publisher.parsers.utils import cross_ref_footnotes


class ScienceDirect(PublisherParser):
    parser_name = "sciencedirect"

    def is_publisher_specific_parser(self):
        return self.domain_in_canonical_link("sciencedirect.com")

    def authors_found(self):
        return self.soup.find_all("a", class_="author") or self.soup.select(
            'div#author-group')

    def get_collab_authors(self):
        groups = self.soup.select('div.author-collaboration div.author-group')
        authors = []
        for group in groups:
            aff = group.select_one('dl.affiliation').text.strip()
            for author_tag in group.select('span.button-link-text'):
                name = author_tag.get_text(separator=' ')
                authors.append({'name': name,
                                'affiliations': [aff],
                                'is_corresponding': None})
        return authors

    def parse(self):
        """Core function returning list of authors with their affiliations."""
        authors = []
        if self.has_collab():
            authors = self.get_collab_authors()

        # Try both HTML and JSON extraction, use whichever has more authors.
        # Tier 1 (<=100 authors): expanded HTML has all authors after
        #   "Show more" click, JSON may be truncated to ~20.
        # Tier 2 (100+ authors): React hard-caps rendered DOM at ~25,
        #   but embedded JSON has all authors.
        # Non-expanded pages: HTML has 0-1 author-groups, JSON is authoritative.
        html_authors = self.get_html_authors()
        json_resp = self.get_json_authors_affiliations_abstract()

        if len(html_authors) > len(json_resp['authors']):
            abstract = json_resp.get('abstract')
            if not abstract:
                if abstract_tags := self.soup.select('div.abstract.author p'):
                    abstract = '\n'.join([tag.text for tag in abstract_tags])
            resp = {"authors": html_authors, "abstract": abstract}
        else:
            resp = json_resp

        resp['authors'].extend(authors)
        return resp

    def get_html_authors(self):
        """Extract authors from expanded HTML (after 'Show more' click).

        Expanded ScienceDirect pages render each author as a separate
        div.author-group containing inline dl.affiliation elements.
        Returns a list of author dicts, or empty list if not expanded format.
        """
        author_groups = self.soup.select('div.author-group')
        # Non-expanded pages have 0-1 author-group divs; expanded have many
        groups_with_names = [
            ag for ag in author_groups
            if ag.select_one('span.given-name') or ag.select_one('span.text.surname')
        ]
        if len(groups_with_names) < 2:
            return []

        authors = []
        for ag in groups_with_names:
            given_el = ag.select_one('span.given-name')
            surname_el = ag.select_one('span.text.surname')
            given = given_el.text.strip() if given_el else None
            family = surname_el.text.strip() if surname_el else None
            if not (given or family):
                continue

            name = " ".join([n for n in [given, family] if n])
            affiliations = [
                dd.text.strip()
                for dd in ag.select('dl.affiliation > dd')
                if dd.text.strip()
            ]
            is_corresponding = bool(ag.select_one('svg[title*="orrespond"]'))

            authors.append({
                "name": name,
                "affiliations": affiliations,
                "is_corresponding": is_corresponding,
            })
        return authors

    @staticmethod
    def _group_footnotes(author_group):
        """Footnotes of an author group: its own children and those nested in its authors' cross-refs."""
        footnotes = []
        for child in author_group.get("$$", []):
            if child.get("#name") == "footnote":
                footnotes.append(child)
            elif child.get("#name") == "author":
                footnotes.extend(cross_ref_footnotes(child))
        return footnotes

    @staticmethod
    def _get_corresponding_ids(author_group):
        ids = set()
        for item in author_group.get('$$', []):
            if 'correspond' in item.get('#name', ''):
                ids.add(item.get('$', {}).get('id'))
        return ids

    def get_json_authors_affiliations_abstract(self):
        if not (science_direct_json := self.extract_json()):
            return {"authors": [], "abstract": None}

        all_authors = self.page_state_authors(science_direct_json)
        # first try parsing abstract text through html
        abstract = None
        if abstract_tags := self.soup.select('div.abstract.author p'):
            abstract = '\n'.join([tag.text for tag in abstract_tags])
        if not abstract:
            # try parsing through json
            abstracts_content = science_direct_json.get("abstracts", {}).get(
                "content", [])
            if abstracts_content:
                abstract = self.abstract_text(abstracts_content)
                abstract = re.sub(r" +", " ", abstract).strip()
        if not abstract:
            # Conference abstracts on ScienceDirect with no separate abstract section render
            # structured Purpose/Background/Methods/Results/Conclusion directly inside div#body.Body.
            body_div = self.soup.select_one("div#body.Body")
            if body_div is not None and not self.soup.select_one("div.abstract.author"):
                body_txt = re.sub(r"\s+", " ", body_div.get_text(" ", strip=True)).strip()
                if (
                    150 <= len(body_txt) <= 3500
                    and re.match(r"^(?:purpose|background|objectives?|aims?|introduction)\s*:", body_txt, re.I)
                    and re.search(r"\b(?:results?|conclusions?)\s*:", body_txt, re.I)
                ):
                    parts = [
                        re.sub(r"\s+", " ", d.get_text(" ", strip=True)).strip()
                        for d in body_div.select('div[id^="p"]')
                    ]
                    parts = [p for p in parts if p]
                    abstract = "\n".join(parts) if parts else body_txt

        return {"authors": all_authors, "abstract": abstract}

    @classmethod
    def page_state_authors(cls, science_direct_json):
        """Authors of the page-state JSON in order, each with the affiliations its author group links to it.

        Its own method so the Elsevier BV parser reads who has which affiliation the same way (#2239)."""
        all_authors = []

        authors_content = science_direct_json.get("authors", {}).get("content",
                                                                     {})
        author_groups = [
            ac for ac in authors_content if ac.get("#name") == "author-group"
        ]
        collab_dicts = [
            d for author_group in author_groups for d in author_group.get("$$", [])
            if d.get('#name') == 'collaboration'
        ]
        collab_author_groups = [obj for d in collab_dicts for obj in d.get('$$', []) if obj.get('#name') == 'author-group']
        author_groups.extend(collab_author_groups)

        # An author's marker can point at an affiliation stored in another author group (#2239). On
        # 0550-3213(85)90091-4 each of three authors is a group of their own; the second author's affiliations
        # d, e, f sit in the third author's group, whose own markers a, b, c point back into the first. Looked up
        # in the author's own group only, the second author kept g alone and the third took d, e, f. So a marker
        # the author's own group does not hold is looked up among every group's affiliations (ids are page-wide).
        page_affiliation_labels = {}
        for author_group in author_groups:
            for label, text in cls._group_affiliations(author_group).items():
                page_affiliation_labels.setdefault(label, text)

        # A correspondence note is page-wide too (#2288): on a page that puts each author in a group of their own, the
        # note sits in one group and the e-mailed co-author in another was taken as corresponding by the e-mail
        # fallback below. Its ids are looked up in every group, and the fallback runs only on a page with no note.
        page_corresponding_ids = set()
        for author_group in author_groups:
            page_corresponding_ids |= cls._get_corresponding_ids(author_group)
            for footnote in cls._group_footnotes(author_group):
                note = " ".join(cls.affiliation_text(p) or "" for p in footnote.get("$$", [])
                                if p.get("#name") == "note-para")
                if footnote.get("$", {}).get("id") and "correspond" in note.lower():
                    page_corresponding_ids.add(footnote["$"]["id"])
        page_corresponding_ids.discard(None)
        emailed = []

        for author_group in author_groups:
            group_authors = []
            group_affiliation_labels = cls._group_affiliations(author_group)
            group_footnote_labels = {}

            footnote_dicts = cls._group_footnotes(author_group)

            corresponding_ids = cls._get_corresponding_ids(author_group)

            for footnote in footnote_dicts:
                footnote_label = footnote.get("$", {}).get("id")
                for footnote_property in footnote.get("$$", []):
                    if footnote_property.get("#name") == "note-para":
                        text = cls.affiliation_text(footnote_property)  # plain {"_": ...} or nested {"$$": [...]}
                        if footnote_label and text:
                            group_footnote_labels[footnote_label] = text

            author_dicts = [
                x for x in author_group.get("$$", []) if
                x.get("#name") == "author"
            ]

            for author in author_dicts:
                given = None
                family = None
                is_corresponding = False
                email_mark = False
                affiliation_labels = []
                for author_property in author.get("$$", []):
                    if author_property.get("#name") == "given-name":
                        given = author_property.get("_")
                    elif author_property.get("#name") == "surname":
                        family = author_property.get("_")
                    elif author_property.get("#name") == "cross-ref":
                        affiliation_label = author_property.get("$", {}).get(
                            "refid")
                        if affiliation_label in group_affiliation_labels:
                            affiliation_labels.append(affiliation_label)
                        elif (
                                (
                                        affiliation_label in group_footnote_labels
                                        and "correspond"
                                        in group_footnote_labels.get(
                                    affiliation_label).lower()
                                )
                                or affiliation_label in corresponding_ids
                                or affiliation_label in page_corresponding_ids  # note in another group (#2288)
                        ):
                            is_corresponding = True
                        elif affiliation_label in page_affiliation_labels:
                            # stored in another author group (#2239)
                            affiliation_labels.append(affiliation_label)
                    elif (
                        # if the page has no correspondence note, use email link as indicator of correspondence
                            not corresponding_ids and not page_corresponding_ids and
                            (author_property.get("#name") == "e-address"
                             or author_property.get(
                                        "#name") == "encoded-e-address"
                            )):
                        is_corresponding = True
                        email_mark = True

                if given or family:
                    group_authors.append(
                        {
                            "name": " ".join([n for n in [given, family] if n]),
                            "affiliation_labels": affiliation_labels,
                            "is_corresponding": is_corresponding,
                        }
                    )
                    emailed.append(email_mark and is_corresponding)

            # The group links by marker when one of its authors points at one of its own affiliations. An
            # author whose markers point into another group has those affiliations either way (#2239); the
            # unmarked authors beside them are read as before.
            group_links_by_label = any(
                label in group_affiliation_labels
                for author in group_authors for label in author["affiliation_labels"])
            for author in group_authors:
                if group_links_by_label or author["affiliation_labels"]:
                    # assign affiliations by label
                    affiliations = [
                        group_affiliation_labels.get(label) or page_affiliation_labels[label]
                        for label in author["affiliation_labels"]
                    ]
                else:
                    # assign all affiliations to all authors
                    affiliations = list(group_affiliation_labels.values())
                all_authors.append(
                    {
                        "name": author["name"],
                        "affiliations": affiliations,
                        "is_corresponding": author["is_corresponding"],
                    }
                )
        # An e-mail on every one of two or more authors singles no one out (#1791's gold, label-v1): ScienceDirect draws
        # an envelope for each author whose e-mail it holds, and on old volumes and IFAC proceedings that is every
        # author (#2288: ~89K works showed every author as corresponding). An e-mail on some authors still marks them.
        if len(all_authors) >= 2 and len(emailed) == len(all_authors) and all(emailed):
            for author in all_authors:
                author["is_corresponding"] = False
        return all_authors

    @classmethod
    def _group_affiliations(cls, author_group):
        """{affiliation id: text} of the affiliations an author group of the page state holds."""
        labels = {}
        for affiliation in author_group.get("$$", []):
            if affiliation.get("#name") not in ("affiliation", "footnote"):
                continue
            affiliation_label = affiliation.get("$", {}).get("id")
            for affiliation_property in affiliation.get("$$", []):
                if affiliation_property.get("#name") == "textfn":
                    text = cls.affiliation_text(affiliation_property)
                    if affiliation_label and text:
                        labels[affiliation_label] = text
        return labels

    # Nodes nested in an affiliation's textfn that are not its text: footnote markers and footnote bodies,
    # page references, phone/fax set as math, e-mail. Oxjob #1794 (live sample: these made up most of the noise).
    _AFFILIATION_SKIP = {"cross-ref", "cross-refs", "footnote", "label", "intra-ref", "math", "e-address",
                         "encoded-e-address"}

    @classmethod
    def affiliation_text(cls, textfn):
        """Text of a page-state affiliation `textfn`, given plainly ({"_": ...}) or nested
        ({"$$": [{"#name": "__text__", ...}, {"#name": "italic", ...}]}), without nested footnotes and references."""
        if isinstance(textfn.get("_"), str):
            return textfn["_"]  # plain text: unchanged from before

        def walk(node):
            if isinstance(node, list):
                return "".join(walk(n) for n in node)
            if not isinstance(node, dict) or node.get("#name") in cls._AFFILIATION_SKIP:
                return ""
            text = node.get("_")
            return text if isinstance(text, str) else walk(node.get("$$", []))

        text = re.sub(r"\s+", " ", walk(textfn.get("$$", []))).strip()
        text = re.sub(r"\s+([,;.])", r"\1", text)
        return re.sub(r"^[\s(),;.]+", "", text).rstrip(" ,;")

    def has_collab(self):
        return bool(self.soup.select('div.author-collaboration'))

    def abstract_text(self, abstracts_json):
        if isinstance(abstracts_json, list):
            return " ".join([self.abstract_text(x) for x in abstracts_json])

        if isinstance(abstracts_json, dict):
            if (text_content := abstracts_json.get("_")) and isinstance(
                    text_content, str
            ):
                if abstracts_json.get("#name") in ["section-title", "alt-text"]:
                    return ""

                return text_content

            if "$$" in abstracts_json:
                return self.abstract_text(abstracts_json["$$"])

        return ""

    def extract_json(self):
        """Finds and loads json that contains affiliation data.

        Tries three methods:
        1. <script type="application/json"> tag (older pages)
        2. window.__PRELOADED_STATE__ = {...} in regular script (raw JSON)
        3. window.__PRELOADED_STATE__ = JSON.parse("...") in regular script (escaped JSON)
        """
        # Method 1: Look for <script type="application/json">
        json_script = self.soup.find("script", type="application/json")
        if json_script:
            raw_json = json_script.text
            loaded_json = json.loads(raw_json)
            if isinstance(loaded_json, str):
                loaded_json = json.loads(loaded_json)
            return loaded_json

        # Method 2: Look for __PRELOADED_STATE__ = {...} (raw JSON)
        for script in self.soup.find_all("script"):
            content = script.string or ""
            if "__PRELOADED_STATE__" in content and "JSON.parse" not in content:
                match = re.search(r"__PRELOADED_STATE__\s*=\s*(\{.*\})\s*;?\s*$", content, re.DOTALL)
                if match:
                    try:
                        return json.loads(match.group(1))
                    except json.JSONDecodeError:
                        continue

        # Method 3: Look for __PRELOADED_STATE__ = JSON.parse("...") (escaped JSON string)
        for script in self.soup.find_all("script"):
            content = script.string or ""
            if "__PRELOADED_STATE__" in content and "JSON.parse" in content:
                # Find the JSON string inside JSON.parse("...")
                for marker in ['window.__PRELOADED_STATE__ = JSON.parse("', '__PRELOADED_STATE__ = JSON.parse("']:
                    start_idx = content.find(marker)
                    if start_idx != -1:
                        start_idx += len(marker)
                        # Find closing ") - use rfind to get the LAST occurrence
                        # since there can be ") inside the escaped JSON strings
                        end_idx = content.rfind('")')
                        if end_idx != -1 and end_idx > start_idx:
                            json_str = content[start_idx:end_idx]
                            # Unescape: \" -> " and \\ -> \
                            json_str = json_str.replace('\\"', '"').replace('\\\\', '\\')
                            try:
                                return json.loads(json_str)
                            except json.JSONDecodeError:
                                continue

        return None

    test_cases = [
        {
            "doi": "10.1016/0022-247x(78)90205-6",
            "result": {
                "authors": [
                    {
                        "name": "Pierre Charrier",
                        "affiliations": [
                            "U.E.R. de Mathématiques et Informatique et Laboratoire associé au C.N.R.S. n∘ 226, Université de Bordeaux 1, 33405 Talence, France"
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Giovanni M Troianiello",
                        "affiliations": [
                            "Istituto Matematico, Universitá di Roma, 00185 Rome, Italy"
                        ],
                        "is_corresponding": None,
                    },
                ],
                "abstract": None,
            },
        },
        {
            "doi": "10.1016/0022-247x(79)90002-7",
            "result": {
                "authors": [
                    {
                        "name": "N Levan",
                        "affiliations": [
                            "Department of System Science, 4532 Boelter Hall, University of California, Los Angeles, California 90024 U.S.A."
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "L Rigby",
                        "affiliations": [
                            "Department of Computing and Control, Huxley Building, Imperial College, London SW7 2BZ, Great Britain"
                        ],
                        "is_corresponding": None,
                    },
                ],
                "abstract": "According to a Theorem of B. Sz.-Nagy and C. Foiaş, every strongly continuous semigroup of contraction operators on a Hilbert space, can be decomposed into a completely non unitary part and a unitary part. In this note we wish to show that by appropriately perturbing its generator, a contraction semigroup can be reduced to a completely non unitary one. In control theory, such a perturbation is related to the so called state feedback, and the reduction presented here has application in the problem of stabilizing linear control systems on a Hilbert space. This will be briefly discussed.",
            },
        },
        {
            "doi": "10.1016/0022-247x(77)90164-0",
            "result": {
                "authors": [
                    {
                        "name": "László Losonczi",
                        "affiliations": [
                            "Department of Mathematics, University of Lagos, Lagos, Nigeria",
                            "Department of Mathematics, Kossuth Lajos University, Debrecen, Hungary",
                        ],
                        "is_corresponding": None,
                    },
                ],
                "abstract": None,
            },
        },
        {
            "doi": "10.1016/0024-3795(85)90253-8",
            "result": {
                "authors": [
                    {
                        "name": "Donald W. Robinson",
                        "affiliations": [
                            "Department of Mathematics Brigham Young University Provo, Utah 84602, USA"
                        ],
                        "is_corresponding": None,
                    },
                ],
                "abstract": "Given an invertible complex matrix T , a description is given of those matrices A with Moore-Penrose inverse A † such that ( TAT -1 ) † = TA † T -1 .",
            },
        },
        {
            "doi": "10.1016/0024-3795(86)90148-5",
            "result": {
                "authors": [
                    {
                        "name": "Robert E. Hartwig",
                        "affiliations": [
                            "Department of Mathematics North Carolina State University Box 8205 Raleigh, North Carolina 27695-820 USA"
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "George P.H. Styan",
                        "affiliations": [
                            "Department of Mathematics and Statistics McGill University 805 ouest, rue Sherbrooke Montréal, Québec, Canada H3A 2K6"
                        ],
                        "is_corresponding": None,
                    },
                ],
                "abstract": "The main result is that Drazin's “star” partial ordering A ⩽ ∗ B holds if and only if A ∠ B and B † −A † =(B−A) † , where A ⩽ ∗ B is defined by A ∗ A = A ∗ B and AA ∗ = BA ∗ , and where A ∠ B denotes rank subtractivity. Here A and B are m × n complex matrices and the superscript † denotes the Moore-Penrose inverse. Several other characterizations of A ⩽ ∗ B are given, with particular emphasis on what extra condition must be added in order that rank subtractivity becomes the stronger “star” order; a key tool is a new canonical form for rank subtractivity. Connections with simultaneous singular-value decompositions, Schur complements, and idempotent matrices are also mentioned.",
            },
        },
        {
            "doi": "10.1016/j.ab.2021.114100",
            "result": {
                "authors": [
                    {
                        "name": "Emma Dreischmeier",
                        "affiliations": [
                            "Wisconsin Institutes of Medical Research, University of Wisconsin-Madison, Madison, WI, USA"
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "William E. Fahl",
                        "affiliations": [
                            "Wisconsin Institutes of Medical Research, University of Wisconsin-Madison, Madison, WI, USA"
                        ],
                        "is_corresponding": True,
                    },
                ],
                "abstract": "PrC-210 is a direct-acting ROS-scavenger. It's active when administered orally, IV, or topically; it has none of the nausea/emesis nor hypotension side effects that have precluded human amifostine use. PrC-210 confers 100% survival to mice and rats that received an otherwise 100% lethal radiation dose and 36% reduction of ischemia-reperfusion-induced mouse myocardial infarct damage, and thus is a viable candidate to prevent human ROS-induced ischemia-reperfusion and ionizing radiation toxicities. We report the first assay for the pharmacologically active PrC-210 thiol in blood. PrC-210 has no double-bonds nor light absorption, so derivatizing the thiol with a UV-absorbing fluorochrome enables quantification. This assay: i) is done on the benchtop; it's read with a fluorescence plate reader, ii) provides linear product formation through 60\xa0min, iii) quantifies μM to low mM rodent blood levels of PrC-210 that confer complete radioprotection, iv) accurately reflects PrC-210 thiol formation of mixed disulfides with other thiols in blood, and v) shows excellent between-day assay outcome with very low standard deviation and coefficient of variation. A fluorescence assay quantifying formation of a PrC-210 thiol-bimane adduct enables measurement of blood PrC-210 thiol. A blood assay will help in the development of PrC-210 for use in the human clinical setting. • Assay quantifies μM-low mM PrC-210 blood concentration that confers 100% radioprotection. • No UV light absorbance, so chemically derivitize PrC-210 to yield a fluorochrome. • Derivitization reaction is specific to active-form PrC-210 thiol in blood. • Assay has very low coefficient of variation, same-day and between-days.",
            },
        },
        {
            "doi": "10.1016/j.ab.2021.114241",
            "result": {
                "authors": [
                    {
                        "name": "Jun Hu",
                        "affiliations": [
                            "College of Information Engineering, Zhejiang University of Technology, Hangzhou, 310023, China"
                        ],
                        "is_corresponding": True,
                    },
                    {
                        "name": "Lin-Lin Zheng",
                        "affiliations": [
                            "College of Information Engineering, Zhejiang University of Technology, Hangzhou, 310023, China"
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Yan-Song Bai",
                        "affiliations": [
                            "College of Information Engineering, Zhejiang University of Technology, Hangzhou, 310023, China"
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Ke-Wen Zhang",
                        "affiliations": [
                            "College of Mechanical Engineering, Zhejiang University of Technology, Hangzhou, 310023, China"
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Dong-Jun Yu",
                        "affiliations": [
                            "School of Computer Science and Engineering, Nanjing University of Science and Technology,Xiaolingwei 200, Nanjing, 210094, China"
                        ],
                        "is_corresponding": True,
                    },
                    {
                        "name": "Gui-Jun Zhang",
                        "affiliations": [
                            "College of Information Engineering, Zhejiang University of Technology, Hangzhou, 310023, China"
                        ],
                        "is_corresponding": True,
                    },
                ],
                "abstract": "Knowledge of protein-ATP interaction can help for protein functional annotation and drug discovery. Accurately identifying protein-ATP binding residues is an important but challenging task to gain the knowledge of protein-ATP interactions, especially for the case where only protein sequence information is given. In this study, we propose a novel method, named DeepATPseq, to predict protein-ATP binding residues without using any information about protein three-dimension structure or sequence-derived structural information. In DeepATPseq, the HHBlits-generated position-specific frequency matrix (PSFM) profile is first employed to extract the feature information of each residue. Then, for each residue, the PSFM-based feature is fed into two prediction models, which are generated by the algorithms of deep convolutional neural network (DCNN) and support vector machine (SVM) separately. The final ATP-binding probability of the corresponding residue is calculated by the weighted sum of the outputted values of DCNN-based and SVM-based models. Experimental results on the independent validation data set demonstrate that DeepATPseq could achieve an accuracy of 77.71%, covering 57.42% of all ATP-binding residues, while achieving a Matthew's correlation coefficient value (0.655) that is significantly higher than that of existing sequence-based methods and comparable to that of the state-of-the-art structure-based predictors. Detailed data analysis show that the major advantage of DeepATPseq lies at the combination utilization of DCNN and SVM that helps dig out more discriminative information from the PSFM profiles. The online server and standalone package of DeepATPseq are freely available at: https://jun-csbio.github.io/DeepATPseq/ for academic use. • DeepATPseq is a novel method for predicting protein-ATP binding residues using position-specific frequency matrix. • The combination utilization of DCNN and SVM helps to dig out more discriminative information from the PSFM profiles. • DeepATPseq could achieve a higher performance than the existing sequence-based methods.",
            },
        },
        # Test case for __PRELOADED_STATE__ JSON extraction (newer ScienceDirect pages)
        # Note: The affiliation strings have encoding artifacts (â\x80\x93 instead of en-dash)
        # due to upstream HTML storage issues - this is expected for this test case
        {
            "doi": "10.1016/j.jde.2019.01.028",
            "result": {
                "authors": [
                    {
                        "name": "Joseph Barrera",
                        "affiliations": [
                            "Department of Mathematics and Computer Science, Converse College, Spartanburg, SC, USA",
                            "Department of Mathematical Sciences, University of Wisconsin\u00e2\u0080\u0093Milwaukee, Milwaukee, WI, USA",
                        ],
                        "is_corresponding": True,
                    },
                    {
                        "name": "Hans Volkmer",
                        "affiliations": [
                            "Department of Mathematical Sciences, University of Wisconsin\u00e2\u0080\u0093Milwaukee, Milwaukee, WI, USA",
                        ],
                        "is_corresponding": False,
                    },
                ],
                "abstract": None,
            },
        },
        # Another __PRELOADED_STATE__ test case
        {
            "doi": "10.1016/j.jobe.2024.110541",
            "result": {
                "authors": [
                    {
                        "name": "Masoud Haddad",
                        "affiliations": [
                            "Faculty of Mechanical Engineering, Yildiz Technical University, 34349, Istanbul, Turkey",
                            "Clean Energy Technologies Institute, Yildiz Technical University, Istanbul, Turkey",
                        ],
                        "is_corresponding": True,
                    },
                    {
                        "name": "Nader Javani",
                        "affiliations": [
                            "Faculty of Mechanical Engineering, Yildiz Technical University, 34349, Istanbul, Turkey",
                            "Clean Energy Technologies Institute, Yildiz Technical University, Istanbul, Turkey",
                        ],
                        "is_corresponding": False,
                    },
                ],
                "abstract": None,
            },
        },
        # Test case for JSON.parse("...") wrapper format (newer ScienceDirect pages)
        {
            "doi": "10.1016/j.jad.2023.05.008",
            "result": {
                "authors": [
                    {
                        "name": "Guoshuai Luo",
                        "affiliations": [
                            "Laboratory of Biological Psychiatry, Institute of Mental Health, Tianjin Anding Hospital, Mental Health Center of Tianjin Medical University, Tianjin, China, 300222",
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Yaxi Li",
                        "affiliations": [
                            "Shanghai Mental Health Center, Shanghai Jiao Tong University School of Medicine, 3210 Humin Rd, Shanghai 201108, China",
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Cong Yao",
                        "affiliations": [
                            "Laboratory of Biological Psychiatry, Institute of Mental Health, Tianjin Anding Hospital, Mental Health Center of Tianjin Medical University, Tianjin, China, 300222",
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Meijuan Li",
                        "affiliations": [
                            "Laboratory of Biological Psychiatry, Institute of Mental Health, Tianjin Anding Hospital, Mental Health Center of Tianjin Medical University, Tianjin, China, 300222",
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Jie Li",
                        "affiliations": [
                            "Laboratory of Biological Psychiatry, Institute of Mental Health, Tianjin Anding Hospital, Mental Health Center of Tianjin Medical University, Tianjin, China, 300222",
                        ],
                        "is_corresponding": True,
                    },
                    {
                        "name": "Xiangyang Zhang",
                        "affiliations": [
                            "Key Laboratory of Mental Health, Institute of Psychology, Chinese Academy of Sciences, Beijing 100101, China",
                        ],
                        "is_corresponding": True,
                    },
                ],
                "abstract": "Anxiety is a common comorbidity in major depressive disorder (MDD)",
            },
        },
    ]

"""
What a reference or a footnote says of its own licence is not the article's (oxjob #1191, ticket 28850).

Springer Nature's article template (link.springer.com, nature.com, BMC) prints the reference list and listed footnotes
on every page, paywalled or not. On sold chapters the page licence was read from them:
- a reference to an open OUP article, "This is an Open Access article distributed under the terms of the Creative
  Commons Attribution License (http://creativecommons.org/licenses/by/3.0/)" (10.1007/978-981-19-7022-1_2);
- a Wikimedia figure source, "Licensed under CC BY 3.0" with the CC link (10.1007/978-3-031-48057-7_11);
- a Nature reference's export metadata, "Cc license type: cc by" (10.1007/978-3-031-70064-4_18);
- a footnote, "This implies that data is in the public domain" (10.1007/978-94-6265-261-3_14).
Each page says "Open Access":"N", isAccessibleForFree false, and (c) the publisher or "under exclusive license to
Springer"; Walden made them hybrid on that licence. The open chapters' own licence, in "Rights and permissions",
stays. Fragments below mirror the live pages (1 Dec 2026); no network.
"""
import pytest

from parseland_lib.parse import parse_page

CHAPTER_URL = "https://link.springer.com/chapter/{}"

REFERENCES = {
    "oup_open_article": """Aguila M, Bevilacqua D, McCulley C (2013) The Author 2013. Published by Oxford University
 Press. This is an Open Access article distributed under the terms of the Creative Commons Attribution License (
 <a data-track="click" data-track-action="external reference" href="http://creativecommons.org/licenses/by/3.0/">
 http://creativecommons.org/licenses/by/3.0/</a> ), which permits unrestricted reuse, distribution. 44(0):1-39""",
    "wikimedia_figure": """Wikimedia Commons: 1D model sheet.
 File:1D_model-sheet.png. Last accessed 08 Jun 2023. Licensed under CC BY 3.0
 <a data-track="click" data-track-action="external reference" href="https://creativecommons.org/licenses/by/3.0">
 https://creativecommons.org/licenses/by/3.0</a>""",
    "nature_export_metadata": """Smith J et al (2020) A study. Sci Rep 10:6520.
 <a href="https://www.nature.com/articles/s41598-020-62870-7">https://www.nature.com/articles/s41598-020-62870-7</a>
 (Bandiera abtest: a Cc license type: cc by Cg type: Nature Research Journals Number: 1 Primary atype: Research
 Publisher: Nature Publishing Group)""",
}

FOOTNOTE = "This implies that data is in the public domain."


def reference_list(text):
    return f"""<section aria-labelledby="Bib1" data-title="References"><div class="c-article-section" id="Bib1-section">
<h2 class="c-article-section__title" id="Bib1">References</h2><div class="c-article-section__content" id="Bib1-content">
<div data-container-section="references"><ul class="c-article-references" data-track-component="outbound reference"
 data-track-context="references section">
<li class="c-article-references__item js-c-reading-companion-references-item">
<p class="c-article-references__text" id="ref-CR1">Doe J (2019) An earlier book. Springer, Cham</p></li>
<li class="c-article-references__item js-c-reading-companion-references-item">
<p class="c-article-references__text" id="ref-CR2">{text}</p></li>
</ul></div></div></div></section>"""


def footnotes(text):
    return f"""<section data-title="Notes"><div class="c-article-section" id="notes-section">
<h2 class="c-article-section__title" id="notes">Notes</h2><div class="c-article-section__content" id="notes-content">
<ol class="c-article-footnote c-article-footnote--listed">
<li class="c-article-footnote--listed__item" id="Fn1"><div class="c-article-footnote--listed__content">
<p>See the Act, Art. 3.</p></div></li>
<li class="c-article-footnote--listed__item" id="Fn2"><div class="c-article-footnote--listed__content">
<p>{text}</p></div></li></ol></div></div></section>"""


OPEN_RIGHTS = """<section data-title="Rights and permissions"><div class="c-article-section" id="rightslink-section">
<h2 class="c-article-section__title" id="rightslink">Rights and permissions</h2>
<div class="c-article-section__content" id="rightslink-content"><p><b>Open Access</b> This chapter is licensed under the
 terms of the Creative Commons Attribution 4.0 International License
 (<a href="http://creativecommons.org/licenses/by/4.0/" rel="license">http://creativecommons.org/licenses/by/4.0/</a>),
 which permits use, sharing, adaptation, distribution and reproduction in any medium or format.</p></div></div></section>"""


def chapter_page(doi, body, open_access=False):
    holder = "The Author(s)" if open_access else "The Author(s), under exclusive license to Springer Nature Switzerland AG"
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="citation_title" content="A chapter"><meta name="citation_author" content="Sharp, William G.">
<meta name="citation_doi" content="{doi}"><meta name="citation_publisher" content="Springer, Cham">
<meta name="citation_pdf_url" content="https://link.springer.com/content/pdf/{doi}.pdf">
<script>window.dataLayer = [{{"content":{{"type":"BookChapter"}},"Open Access":"{'Y' if open_access else 'N'}"}}];</script>
<script type="application/ld+json">{{"@context":"https://schema.org","@type":"Chapter",
"isAccessibleForFree":{'true' if open_access else 'false'}}}</script>
<title>A chapter | SpringerLink</title></head><body><main class="c-article-main-column u-float-left">
<div class="c-article-header"><h1 class="c-article-title">A chapter</h1></div>
<section data-title="Abstract"><div class="c-article-section" id="Abs1-section"><h2 id="Abs1">Abstract</h2>
<div class="c-article-section__content" id="Abs1-content"><p>What the chapter is about.</p></div></div></section>
{body}
<section data-title="Copyright information"><div class="c-article-section" id="copyright-information-section">
<div class="c-article-section__content" id="copyright-information-content"><p>&#169; 2023 {holder}</p></div></div></section>
</main></body></html>"""


@pytest.mark.parametrize("kind", sorted(REFERENCES))
def test_a_references_licence_is_not_the_chapters(kind):
    doi = "10.1007/978-3-031-48057-7_11"
    page = chapter_page(doi, reference_list(REFERENCES[kind]))
    assert parse_page(page, "doi", CHAPTER_URL.format(doi))["license"] is None


def test_a_footnotes_public_domain_is_not_the_chapters():
    doi = "10.1007/978-94-6265-261-3_14"
    page = chapter_page(doi, footnotes(FOOTNOTE))
    assert parse_page(page, "doi", CHAPTER_URL.format(doi))["license"] is None


@pytest.mark.parametrize("kind", sorted(REFERENCES))
def test_an_open_chapters_own_licence_stays(kind):
    doi = "10.1007/978-3-030-38490-6_3"
    page = chapter_page(doi, OPEN_RIGHTS + reference_list(REFERENCES[kind]) + footnotes(FOOTNOTE), open_access=True)
    assert parse_page(page, "doi", CHAPTER_URL.format(doi))["license"] == "cc-by"


def test_an_open_chapter_citing_a_cc_by_nc_work_stays_cc_by():
    doi = "10.1007/978-3-030-38490-6_3"
    cited = ("Roe R (2018) Open data. PLoS ONE 13:e0200000. Licensed under CC BY-NC 4.0 "
             '<a href="https://creativecommons.org/licenses/by-nc/4.0/">https://creativecommons.org/licenses/by-nc/4.0/</a>')
    page = chapter_page(doi, OPEN_RIGHTS + reference_list(cited), open_access=True)
    assert parse_page(page, "doi", CHAPTER_URL.format(doi))["license"] == "cc-by"

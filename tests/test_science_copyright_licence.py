"""
A Science journals article's licence is its "Copyright" section (oxjob #1150, ticket 30247).

science.org article pages (Science, Science Advances, Science Translational Medicine, Science Immunology, Science
Signaling, Science Robotics) state the article's own licence once, in <section class="core-copyright">: "Distributed
under a Creative Commons Attribution License 4.0 (CC BY)" with its creativecommons.org link on an open article, "This is
an article distributed under the terms of the Science Journals Default License" on a sold one. A sold article's page
still names Creative Commons elsewhere, in sentences about other things: the funders' rights-retention lines in its
acknowledgments, which license the author's accepted manuscript, and a dataset's licence. The whole-page search read
each as the article's cc-by, so ~100 sold articles were served hybrid CC BY on the DOI (10.1126/scitranslmed.adh0185:
"For the purpose of open access, the author has applied a CC BY public copyright license to any author accepted
manuscript version arising."). 21 of 21 sampled archived pages of those articles print the Default License in the
section and no Creative Commons link anywhere.

What must not change: an open article keeps its licence; a science.org page without the section, and every other
host, keep the whole-page search; the rights-retention sentence on a repository record is unchanged (#2239, round 3).

The fragments mirror archived science.org pages (web.archive.org captures of 2023-2025, read 17 Dec 2026); no network.
"""
import pytest

from parseland_lib.legacy_parse_utils.pdf import find_normalized_license
from parseland_lib.legacy_parse_utils.version_and_license import license_search_text, science_article_license_text
from parseland_lib.parse import parse_page

SCIENCE_URL = "https://www.science.org/doi/10.1126/scitranslmed.adh0185"
CANONICAL = '<link rel="canonical" href="https://www.science.org/doi/10.1126/scitranslmed.adh0185">'

DEFAULT_SECTION = (
    '<section class="core-copyright"><h4>Copyright</h4><div role="paragraph">Copyright © 2024 The Authors, some rights '
    'reserved; exclusive licensee American Association for the Advancement of Science. No claim to original U.S. '
    'Government Works.</div><div role="paragraph">This is an article distributed under the terms of the <a '
    'href="https://www.science.org/content/page/science-licenses-journal-article-reuse">Science Journals Default '
    'License</a>.</div></section>')


def open_section(name, short, path):
    return (
        '<section class="core-copyright"><h4>Copyright</h4><div role="paragraph">Copyright © 2023 The Authors, some '
        'rights reserved; exclusive licensee American Association for the Advancement of Science. No claim to original '
        f'U.S. Government Works. Distributed under a Creative Commons {name} License 4.0 ({short}).</div><div '
        f'role="paragraph"><a href="https://creativecommons.org/licenses/{path}/4.0/">https://creativecommons.org/'
        f'licenses/{path}/4.0/</a></div><div role="paragraph">This is an open-access article distributed under the '
        f'terms of the <a href="https://creativecommons.org/licenses/{path}/4.0/">Creative Commons {name} license</a>.'
        '</div></section>')


CC_BY_SECTION = open_section("Attribution", "CC BY", "by")
CC_BY_NC_SECTION = open_section("Attribution NonCommercial", "CC BY-NC", "by-nc")

UKRI = ("Raw data from figures are in data file S3. For the purpose of open access, the author has applied a CC BY "
        "public copyright license to any author accepted manuscript version arising.")
UKRI_LONG = ("For the purpose of open access, the authors have applied a Creative Commons Attribution (CC BY) license to "
             "any Author Accepted Manuscript version arising from this submission.")
HHMI = ("This article is subject to HHMI's Open Access to Publications policy. HHMI lab heads have previously granted a "
        "nonexclusive CC BY 4.0 license to the public and a sublicensable license to HHMI in their research articles. "
        "Pursuant to those licenses, the author-accepted manuscript of this article can be made freely available under "
        "a CC BY 4.0 license immediately upon publication.")
REPOSITORY = ("The author has made the Author Accepted Manuscript version of this article available under a CC BY "
              "license in the University of Cambridge institutional repository Apollo.")
APPLIED = ("For the purposes of Open Access, a CC BY public copyright license is applied to any Author Accepted "
           "Manuscript (AAM) version arising from this submission.")
DATASET = ("The dataset used for the present analysis is publicly available under a CC BY license in (20), and details "
           "on how the dataset was compiled can be found in (21).")


def science_page(acknowledgments, section=DEFAULT_SECTION, head=CANONICAL):
    return ('<html><head><title>High-throughput mass spectrometry maps the sepsis plasma proteome | Science '
            f'Translational Medicine</title>{head}</head><body><main><h1>High-throughput mass spectrometry maps the '
            'sepsis plasma proteome</h1><div class="denial-block">Get full access to this article. View all available '
            'purchase options and get full access to this article.</div><section id="acknowledgments"><h2>'
            f'Acknowledgments</h2><div role="paragraph">{acknowledgments}</div></section>{section}</main></body></html>')


@pytest.mark.parametrize("acknowledgments", [UKRI, UKRI_LONG, HHMI, REPOSITORY, APPLIED, DATASET])
def test_a_sold_article_has_no_licence_whatever_its_acknowledgments_say(acknowledgments):
    page = science_page(acknowledgments)
    assert find_normalized_license(license_search_text(page, SCIENCE_URL)) is None
    assert parse_page(page, "doi", SCIENCE_URL)["license"] is None


@pytest.mark.parametrize("section, expected", [(CC_BY_SECTION, "cc-by"), (CC_BY_NC_SECTION, "cc-by-nc")])
@pytest.mark.parametrize("acknowledgments", [UKRI, HHMI, "Funding: none."])
def test_an_open_article_keeps_its_own_licence(section, expected, acknowledgments):
    assert parse_page(science_page(acknowledgments, section), "doi", SCIENCE_URL)["license"] == expected


def test_the_section_is_read_on_a_page_found_by_its_canonical_link():
    page = science_page(UKRI)
    assert science_article_license_text(page, None) is not None
    assert find_normalized_license(license_search_text(page, None)) is None
    assert find_normalized_license(license_search_text(science_page(UKRI, CC_BY_SECTION), None)) == "cc-by"


def test_a_science_page_without_the_section_keeps_the_whole_page_search():
    page = science_page(UKRI, section="", head="")
    assert science_article_license_text(page, SCIENCE_URL) is None
    assert parse_page(page, "doi", SCIENCE_URL)["license"] == "cc-by"  # (as before: nothing on the page says otherwise)


def test_another_host_with_the_same_markup_keeps_the_whole_page_search():
    page = science_page(UKRI, head="")
    url = "https://journals.example.org/doi/10.1234/abc"
    assert science_article_license_text(page, url) is None
    assert parse_page(page, "doi", url)["license"] == "cc-by"


@pytest.mark.parametrize("url", ["https://spj.science.org/doi/10.34133/research.1177",
                                 "https://journals.example.org/doi/10.1126/science.abc"])
def test_science_partner_journals_and_other_hosts_keep_the_whole_page_search(url):
    page = science_page(UKRI, head="")
    assert science_article_license_text(page, url) is None
    assert parse_page(page, "doi", url)["license"] == "cc-by"


def test_the_rights_retention_sentence_on_a_repository_record_is_unchanged():
    page = f"<html><head><title>t</title></head><body><main><h1>A record</h1><p>{UKRI_LONG}</p></main></body></html>"
    assert parse_page(page, "pmh", "https://repository.example.org/record/7")["license"] == "cc-by"

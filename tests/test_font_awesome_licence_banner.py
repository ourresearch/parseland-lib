"""
Font Awesome's licence banner licenses its icons, not the work (oxjob #3535, ticket 30081).

Every inline Font Awesome 5/6 icon and stylesheet carries the banner
    <!--! Font Awesome Free 6.7.1 by @fontawesome - https://fontawesome.com License - https://fontawesome.com/license/free
    (Icons: CC BY 4.0, Fonts: SIL OFL 1.1, Code: MIT License) Copyright 2024 Fonticons, Inc. -->
in an <svg>, or the same "(Icons: CC BY 4.0, Fonts: SIL OFL 1.1, Code: MIT License)" in a /*! ... */ comment of a
<style>. STM Journals' article pages (journals.stmjournals.com, Crossref prefix 10.37591) print it in their menu icons
and offer each article for sale ("Purchase Article Request (30 $)"); the whole-page licence search read the banner as
cc-by, so every article was served hybrid CC BY (11 of 11 sampled pages: the banner is their only Creative Commons
text). The same pages print their reference list as the <ol> after <h4 id="reference">References</h4>, and a
reference citing a licence page made a sold article cc-by-nc-nd. The fragments below mirror journals.stmjournals.com/etl/article=2025/view=238296/ (fetched 15 Dec 2026); no
network.
"""
import pytest

from parseland_lib.parse import parse_page

PAGE_URL = "https://journals.stmjournals.com/etl/article=2025/view=238296/"
PDF_URL = ("https://journals.stmjournals.com/wp-content/uploads/formidable/26/"
           "14a2c2a1-33-43-matriarchal-influence-and-spiritual-identity-.pdf")

SVG_ICON = ('<svg class="tcb-icon" viewBox="0 0 448 512" data-id="icon-align-justify-solid"><!--! Font Awesome Free '
            '6.7.1 by @fontawesome - https://fontawesome.com License - https://fontawesome.com/license/free (Icons: CC '
            'BY 4.0, Fonts: SIL OFL 1.1, Code: MIT License) Copyright 2024 Fonticons, Inc. --><path d="M448 64c0-17.7'
            '-14.3-32-32-32L32 32C14.3 32 0 46.3 0 64"></path></svg>')

STYLESHEET = ("<style>/*!\n * Font Awesome Free 5.15.4 by @fontawesome - https://fontawesome.com\n * License - "
              "https://fontawesome.com/license/free (Icons: CC BY 4.0, Fonts: SIL OFL 1.1, Code: MIT License)\n */\n"
              ".fa,.fas{-moz-osx-font-smoothing:grayscale;display:inline-block}</style>")


REFERENCES = """<div style="padding: 5px;"><div class="edt1" style="display: none;"></div>
<h4 id="reference" style="margin: 10px 0px 0px 0px; padding: 0px 10px;"><b>References</b></h4>
<p style="text-align: center; margin: 10px;"> <ol>
<li>Abera YA. Sustainable building materials: A comprehensive study. Next Mater. 2024; 5: 100338.</li>
<li>United Nations Economic Commission for Europe (UNECE). (2024 Feb 28). Sustainable Development Goals. [Online].
[cited 2025 Apr 30]. Available from: http://creativecommons.org/licenses/by-nc-nd/4.0/</li>
<li>Tazmeen T, Mir FQ. Sustainability through materials: A review of green options in construction.</li>
</ol></p></div>"""


def stm_page(head="", icon=SVG_ICON, statement="", back=""):
    return f"""<!doctype html><html lang="en-US"><head><meta charset="UTF-8">
<meta name="citation_title" content="Matriarchal Influence and Spiritual Identity: Exploring Women's Spirituality in Young Sheldon">
<meta name="citation_author" content="Geeta">
<meta name="citation_journal_title" content="Emerging Trends in Languages">
<meta name="citation_publisher" content="STM Journals">
<meta name="citation_publication_date" content="2025/11/11">
<meta name="citation_pdf_url" content="{PDF_URL}">
<title>Matriarchal Influence and Spiritual Identity | Emerging Trends in Languages</title>{head}</head><body>
<div class="thrv_widget_menu"><ul class="tve_w_menu"><li class="menu-item"><a href="https://journals.stmjournals.com/">
<span class="m-icon">{icon}</span><span class="tve-disabled-text-inner">Journals</span></a></li></ul></div>
<div class="dvct"><h1>Matriarchal Influence and Spiritual Identity: Exploring Women's Spirituality in Young Sheldon</h1>
<p><strong>Abstract</strong></p><p>This study explores how matriarchal figures shape the spiritual identity of the women
in the television series Young Sheldon, reading its family dynamics through spiritual feminism.</p>{statement}</div>
<section><div id="logina" style="display: none;"><a href="{PDF_URL}" target="_blank" rel="noopener">Full Text PDF</a>
</div><div id="logoutb" style="display: none;"><a class="pdfdv12" href="https://journals.stmjournals.com/purchase-article/?pubid=112872">
<button>Purchase Article Request (30 $) </button></a></div></section>
<div class="frm_no_entries"><style>#logoutb{{display:block !important;}} .amil{{display:none;}}</style></div>
{back}</body></html>"""


def test_icon_banner_is_no_licence_and_the_pdf_stays():
    parsed = parse_page(stm_page(), "doi", PAGE_URL)
    assert parsed["license"] is None
    assert {"url": PDF_URL, "content_type": "pdf"} in parsed["urls"]


def test_stylesheet_banner_is_no_licence():
    assert parse_page(stm_page(head=STYLESHEET, icon=""), "doi", PAGE_URL)["license"] is None


def test_a_licence_page_cited_in_the_references_is_no_licence():
    parsed = parse_page(stm_page(back=REFERENCES), "doi", PAGE_URL)
    assert parsed["license"] is None
    assert {"url": PDF_URL, "content_type": "pdf"} in parsed["urls"]


@pytest.mark.parametrize("statement, licence", [
    ('<p>This article is distributed under the terms of the <a rel="license" '
     'href="https://creativecommons.org/licenses/by-nc/4.0/">Creative Commons Attribution-NonCommercial 4.0 '
     'International License</a>.</p>', "cc-by-nc"),
    ('<p>&copy; The Author(s) 2025. This is an open access article under the <a rel="license" '
     'href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a> license.</p>', "cc-by"),
])
def test_the_works_own_licence_stays_beside_the_banner(statement, licence):
    assert parse_page(stm_page(head=STYLESHEET, statement=statement), "doi", PAGE_URL)["license"] == licence

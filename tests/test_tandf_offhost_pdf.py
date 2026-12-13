"""Taylor & Francis (www.tandfonline.com) PDF-link handling. Oxjob #1166 (ZD 29801).

A T&F article's own PDF sits on the page's host (/doi/pdf/10.1080/...). A .pdf anchor on another host is a source the
article cites: on 'The code is the policy' (10.1080/10841806.2025.2585729) the generic finder took the UN Joint
Inspection Unit report JIU/REP/2020/7, linked from the reference list, as the article's PDF, and 1,238 more T&F works
carried a cited report, preregistration or thesis the same way. With the link dropped, find_tandfonline_pdf_link gives
the page's own /doi/pdf/ route from the canonical URL.

Hand-crafted HTML modelled on a T&F (Atypon) article page; no network.
"""
from bs4 import BeautifulSoup

from parseland_lib.legacy_parse_utils.fulltext import is_eup_offhost_pdf, parse_publisher_fulltext_location
from parseland_lib.parse import parse_page

DOI = "10.1080/10841806.2025.2585729"
PAGE = f"https://www.tandfonline.com/doi/full/{DOI}"
CITED_PDF = "https://www.unjiu.org/sites/www.unjiu.org/files/jiu_rep_2020_7_english.pdf"
OWN_PDF = f"https://www.tandfonline.com/doi/pdf/{DOI}"


def _tandf_page(own_pdf=False):
    own = f'<a class="show-pdf" href="/doi/pdf/{DOI}">PDF</a>' if own_pdf else ""
    return f"""
    <html><head>
      <link rel="canonical" href="{PAGE}" />
      <meta name="dc.Title" content="The code is the policy" />
    </head><body>
      <div class="article-tools">{own}</div>
      <div class="hlFld-Fulltext">
        <ul class="references">
          <li>Joint Inspection Unit. (2020). Blockchain Applications in the United Nations System: Towards a State
              of Readiness (JIU/REP/2020/7). United Nations. <a href="{CITED_PDF}">{CITED_PDF}</a></li>
        </ul>
      </div>
    </body></html>
    """


def _pdf_urls(html, resolved_url):
    out = parse_page(html, "doi", resolved_url)
    return [u["url"] for u in out["urls"] if u["content_type"] == "pdf"]


def test_cited_pdf_on_another_host_is_not_the_articles_pdf():
    assert CITED_PDF not in _pdf_urls(_tandf_page(), PAGE)


def test_page_own_pdf_route_replaces_the_cited_pdf():
    soup = BeautifulSoup(_tandf_page(), "lxml")
    assert parse_publisher_fulltext_location(soup, PAGE)["pdf_url"] == OWN_PDF


def test_own_pdf_is_kept():
    soup = BeautifulSoup(_tandf_page(own_pdf=True), "lxml")
    assert parse_publisher_fulltext_location(soup, PAGE)["pdf_url"] == OWN_PDF


def test_helper():
    assert is_eup_offhost_pdf(CITED_PDF, PAGE)
    assert is_eup_offhost_pdf("https://arxiv.org/pdf/2309.07610.pdf", "https://tandfonline.com/doi/abs/10.1080/x")
    assert not is_eup_offhost_pdf(OWN_PDF, PAGE)
    assert not is_eup_offhost_pdf(f"/doi/pdf/{DOI}", PAGE)
    assert not is_eup_offhost_pdf("https://tandfonline.com/doi/pdf/10.1080/x", PAGE)
    # a page on one guarded site never accepts a PDF on the other
    assert is_eup_offhost_pdf("https://www.euppublishing.com/doi/pdf/10.3366/x", PAGE)
    # Taylor & Francis books (www.taylorfrancis.com) and journals that left T&F are untouched
    assert not is_eup_offhost_pdf(CITED_PDF, "https://www.taylorfrancis.com/chapters/edit/10.4324/x")
    assert not is_eup_offhost_pdf(CITED_PDF, "https://journals.sagepub.com/doi/10.1080/x")

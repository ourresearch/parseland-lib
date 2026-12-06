"""Edinburgh University Press (www.euppublishing.com) PDF-link handling. Oxjob #1166 (ZD 29111).

An EUP article's own PDF sits on the page's host (/doi/pdf/10.3366/...?download=true). A .pdf anchor on another host
is a source the article cites: on 'Sentencing in Scotland 2025' (10.3366/elr.2026.1018) the generic finder took the
Scottish Sentencing Council's 2022 literature review as the article's PDF, and 52 more EUP works carried a UN, OECD,
government or other cited PDF the same way.

Hand-crafted HTML modelled on an EUP (Atypon) article page; no network.
"""
from bs4 import BeautifulSoup

from parseland_lib.legacy_parse_utils.fulltext import is_eup_offhost_pdf, parse_publisher_fulltext_location
from parseland_lib.parse import parse_page

PAGE = "https://www.euppublishing.com/doi/full/10.3366/elr.2026.1018"
CITED_PDF = ("https://www.scottishsentencingcouncil.org.uk/media/nvniyfjn/"
             "20220519-research-comparing-sentencing-final-as-published.pdf")
OWN_PDF = "https://www.euppublishing.com/doi/pdf/10.3366/elr.2026.1018?download=true"


def _eup_page(own_pdf=False):
    own = '<a class="show-pdf" href="/doi/pdf/10.3366/elr.2026.1018?download=true">PDF</a>' if own_pdf else ""
    return f"""
    <html><head>
      <link rel="canonical" href="{PAGE}" />
      <meta name="dc.Title" content="Sentencing in Scotland 2025" />
    </head><body>
      <div class="article-tools">{own}</div>
      <div class="hlFld-Fulltext">
        <p>The Council's research on comparative sentencing
           (<a href="{CITED_PDF}">{CITED_PDF}</a>) found ...</p>
      </div>
    </body></html>
    """


def _pdf_urls(html, resolved_url):
    out = parse_page(html, "doi", resolved_url)
    return [u["url"] for u in out["urls"] if u["content_type"] == "pdf"]


def test_cited_pdf_on_another_host_is_not_the_articles_pdf():
    assert _pdf_urls(_eup_page(), PAGE) == []


def test_doi_router_resolved_url_still_gated_via_canonical():
    # parse_page sniffs the canonical off a bare doi.org resolved_url; the guard must fire either way.
    assert _pdf_urls(_eup_page(), "https://doi.org/10.3366/elr.2026.1018") == []


def test_own_pdf_is_kept():
    assert _pdf_urls(_eup_page(own_pdf=True), PAGE) == [OWN_PDF]


def test_same_link_on_another_publisher_is_untouched():
    # The guard is EUP's only: the same markup on another host still yields the link (other hosts aren't measured).
    assert _pdf_urls(_eup_page(), "https://example-press.org/doi/full/10.1234/x.1") == [CITED_PDF]


def test_helper():
    assert is_eup_offhost_pdf(CITED_PDF, PAGE)
    assert is_eup_offhost_pdf("https://https///civilrecords.irishgenealogy.ie/x.pdf", PAGE)
    assert not is_eup_offhost_pdf(OWN_PDF, PAGE)
    assert not is_eup_offhost_pdf("/doi/pdf/10.3366/elr.2026.1018?download=true", PAGE)
    assert not is_eup_offhost_pdf("https://euppublishing.com/doi/pdf/10.3366/x", "https://euppublishing.com/doi/10.3366/x")
    assert not is_eup_offhost_pdf(CITED_PDF, "https://www.degruyterbrill.com/document/doi/10.3366/x/html")
    assert not is_eup_offhost_pdf(CITED_PDF, None)


def test_fulltext_location_direct():
    soup = BeautifulSoup(_eup_page(), "lxml")
    assert parse_publisher_fulltext_location(soup, PAGE)["pdf_url"] is None
    soup = BeautifulSoup(_eup_page(own_pdf=True), "lxml")
    assert parse_publisher_fulltext_location(soup, PAGE)["pdf_url"] == OWN_PDF

"""A reference list that only a heading marks must never supply the article PDF. Oxjob #3733.

WordPress, Elementor, Wix and hand-made journal templates put the reference list in plain <p> / <ol> elements after
a "References" line, with no container class the bad-section list can name, so a cited report's PDF became the
article's PDF: Revista FT (777 works read bronze on one, Q4 accuracy check #3722), publish.fun (ZD 31211),
1economic.ru's journals ("Источники:"), ecfor.ru ("Литература/References"), Revista sanitaria ("BIBLIOGRAFÍA").

A link under such a heading is dropped only when it leads to another site: flat templates put the article's own
download link after the references (jeas.ruet.ac.bd, nasledie-journal.ru, gk.fncbst.ru), and those stay.

Hand-crafted HTML that mirrors the ancestor chains of the live pages, read 27 Dec 2026; no network.
"""
from parseland_lib.parse import parse_page

WORLD_BANK_PDF = "https://www.who.int/publications/commodity-markets-outlook-2020.pdf"


def _pdf_urls(html, resolved_url):
    out = parse_page(html, "doi", resolved_url)
    return [u["url"] for u in out["urls"] if u["content_type"] == "pdf"]


def _page(body, head=""):
    return f"<html><head><title>x</title>{head}</head><body>{body}</body></html>"


def test_wordpress_paragraph_heading_reference_pdf_is_dropped():
    # Revista FT (revistaft.com.br): <p><strong>References</strong></p> then one <p> per reference
    html = _page(f"""
      <article class="post"><div class="entry-content">
        <p class="wp-block-paragraph">The author declares no competing interests.</p>
        <p class="wp-block-paragraph"><strong>References</strong></p>
        <p class="wp-block-paragraph">1. Abralatas. (2023). <em>Brazil achieves 98.7%</em>.</p>
        <p class="wp-block-paragraph">57. World Bank. (2021). Retrieved from <a href="{WORLD_BANK_PDF}">{WORLD_BANK_PDF}</a></p>
      </div></article>
    """)
    resolved = "https://example-press.org/from-can-to-sheet-a-critical-review/"
    assert _pdf_urls(html, resolved) == []
    # the heading, not some other filter, is what drops it
    assert _pdf_urls(html.replace("<strong>References</strong>", "<strong>Results</strong>"), resolved) == [WORLD_BANK_PDF]


def test_list_after_a_portuguese_heading_is_dropped():
    # Revista FT (revistaft.com.br): <p><strong>REFERÊNCIAS</strong></p><ol class="wp-block-list">
    cited = "https://www.who.int/pdf/mental/v13n24/v13n24a02.pdf"
    html = _page(f"""
      <div class="entry-content">
        <p><strong>REFERÊNCIAS</strong></p>
        <ol class="wp-block-list"><li>Braga, C. P. (2019). Políticas.</li></ol>
        <ol start="17" class="wp-block-list"><li>Romagnoli RC. Disponivel em: <a href="{cited}">{cited}</a></li></ol>
      </div>
    """)
    assert _pdf_urls(html, "https://example-press.org/participacao-dos-familiares/") == []


def test_russian_colon_heading_and_slash_pair_are_read():
    cited = "https://www.un.org/f/posts/43/351867/social-impact-report-2024-ru.pdf"
    colon = _page(f"""
      <div class="post-single"><div><div>
        <p>Источники:</p>
        <p>1. Газпром. Отчёт. URL: <a href="{cited}">{cited}</a></p>
      </div></div></div>
    """)
    assert _pdf_urls(colon, "https://example-press.org/lib/126879") == []
    pair = _page(f"""
      <div class="entry-content"><p>
        <h2>Литература/References</h2>
        <section id="publication-references"><ol><li><a href="{cited}">{cited}</a></li></ol></section>
      </p></div>
    """)
    assert _pdf_urls(pair, "https://example-press.org/publication/metodika-otsenki/") == []


def test_publish_fun_arxiv_reference_under_a_bare_list_is_dropped():
    # publish.fun once served the list without a class (ZD 31211): the heading is what is left to read
    cited = "https://arxiv.org/pdf/2508.15691v2"
    html = _page(f"""
      <main><article>
        <p>Every released file is bound by results/artifact-sha256.json.</p>
        <h2 id="references">References</h2>
        <ol><li>[1] J. Zylberman et al., arXiv:2508.15691v2. versioned PDF: <a href="{cited}">{cited}</a></li></ol>
      </article></main>
    """)
    assert _pdf_urls(html, "https://example-press.org/papers/PF-261029.000002") == []


def test_own_download_link_after_the_references_is_kept():
    # gk.fncbst.ru, nasledie-journal.ru: the article's own file sits after the references in a flat template
    own = "http://example-press.org/wp-content/uploads/Sheveleva-2.pdf"
    html = _page(f"""
      <main id="main">
        <p><strong>References</strong></p>
        <p>1. Smith J. A cited report. <a href="https://www.who.int/3/report.pdf">report.pdf</a></p>
        <p>The article was submitted 19.03.2023.</p>
        <a href="{own}">Download</a>
      </main>
    """)
    assert _pdf_urls(html, "http://example-press.org/2024/06/article-38/") == [own]


def test_relative_own_link_after_the_references_is_kept():
    html = _page("""
      <div class="content">
        <h3>References</h3>
        <p>1. A cited report. <a href="https://www.nber.org/report.pdf">report.pdf</a></p>
        <p><a href="/core/public/storage/papers/jeas.122.pdf">Full text PDF</a></p>
      </div>
    """)
    assert _pdf_urls(html, "https://example-press.org/journal/article/122") == [
        "https://example-press.org/core/public/storage/papers/jeas.122.pdf"
    ]


def test_unknown_site_drops_nothing():
    # parsed under its doi.org address with no canonical link or og:url: the page's site is unknown, so no link is
    # judged off-site and the finder reads the page as before
    html = _page("""<div><h3>References</h3><p><a href="https://www.nber.org/report.pdf">report.pdf</a></p></div>""")
    assert _pdf_urls(html, "https://doi.org/10.63414/jeas.v.10.n2.2026.122") == ["https://www.nber.org/report.pdf"]


def test_doi_address_reads_the_canonical_site():
    # parsed under its doi.org address: the canonical link names the page's own site
    html = _page(
        f"""<div><p><strong>REFERENCES</strong></p><p>2. VA. <a href="https://www.who.int/files/fs.pdf">fs.pdf</a></p></div>""",
        head='<link rel="canonical" href="https://example-press.org/view/community-care-consultations"/>',
    )
    assert _pdf_urls(html, "https://doi.org/10.37765/ajmc.2026.89901") == []


def test_section_after_the_references_keeps_its_links():
    # the marked run stops at the next real heading
    html = _page(f"""
      <div class="article">
        <h2>References</h2>
        <ol><li><a href="https://www.who.int/report.pdf">WHO</a></li></ol>
        <h2>Supplementary material</h2>
        <p><a href="https://arxiv.org/pdf/2508.00001v1">Download the article PDF</a></p>
      </div>
    """)
    assert _pdf_urls(html, "https://example-press.org/article/1") == ["https://arxiv.org/pdf/2508.00001v1"]


def test_a_references_menu_entry_is_not_a_heading():
    # a "References" tab or menu link marks nothing after it
    cited_or_own = "https://arxiv.org/pdf/2508.00002v1"
    html = _page(f"""
      <ul class="tabs"><li><a href="#abstract">Abstract</a></li><li><a href="#refs">References</a></li></ul>
      <div class="tools"><p><a href="{cited_or_own}">Download PDF</a></p></div>
    """)
    assert _pdf_urls(html, "https://example-press.org/article/1") == [cited_or_own]


def test_csl_bibliography_entries_are_a_reference_container():
    # pharmaceutical-journal.com: WordPress Academic Blogger's Toolkit, citeproc entries
    html = _page("""
      <section aria-label="Bibliography" class="wp-block-abt-bibliography abt-bibliography" role="region">
        <ol class="abt-bibliography__body"><li id="1824246413"><div class="csl-entry">
          <div class="csl-left-margin">1.</div><div class="csl-right-inline">Generic medicines: an overview.
          <a href="https://www.who.int/static/assets/generic-medicines-an-overview.pdf">pdf</a></div>
        </div></li></ol>
      </section>
    """)
    assert _pdf_urls(html, "https://example-press.org/article/opinion/is-our-medicines-supply") == []


def test_most_downloaded_menu_entry_is_not_the_pdf():
    html = _page('<ul><li><a href="/articles/mostdownload.php">Most downloaded articles</a></li></ul>')
    assert _pdf_urls(html, "https://example-press.org/journal/view.php?doi=10.3350/cmh.2024.0252") == []


def test_numbered_and_split_headings_are_read():
    # Revista FT (revistaft.com.br): "6 REFERÊNCIAS", "<strong>5.</strong> <strong>REFERÊNCIAS</strong>",
    # "<strong><a id="_Toc17604">7.</a> REFERÊNCIAS</strong>"
    cited = "https://www.who.int/saude/pt-br/centrais-de-conteudo/publicacoes/boletim.pdf"
    resolved = "https://example-press.org/um-artigo/"
    for heading in ("<strong>6 REFERÊNCIAS</strong>",
                    "<strong>5.</strong>&nbsp; <strong>REFERÊNCIAS</strong>",
                    '<strong><a id="_Toc17604">7.</a> REFERÊNCIAS</strong>',
                    "<strong>LISTA DE REFERÊNCIAS</strong>"):
        html = _page(f"""
          <div class="entry-content">
            <p class="wp-block-paragraph">{heading}</p>
            <p class="wp-block-paragraph">BRASIL. Boletim. Disponível em: <a href="{cited}">{cited}</a></p>
          </div>
        """)
        assert _pdf_urls(html, resolved) == [], heading

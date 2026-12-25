"""Frontiers articles that print no abstract (oxjob #3498).

Markup is cut down from stored pages of Frontiers' current template (ArticleDetailsV4). An article with an abstract
heads it "Abstract" inside div.ArticleContent. One without (editorial, opinion, commentary, data report, correction)
still fills citation_abstract, with its whole body or its opening lines, and that text was served as its abstract.
"""
from parseland_lib.parse import parse_page

URL = "https://doi.org/10.3389/fmed.2025.1692433"
PARAS = ["Importantly, positioning AID within the delirium framework also raises the possibility that systemic "
         "inflammation, not only infection, drives the acute change in attention seen on the ward.",
         "The authors propose a staged work-up that starts with the drug chart and ends with a lumbar puncture, and we "
         "agree with the order, though not with the threshold they set for imaging in older patients."]
BODY = " ".join(PARAS)
ABSTRACT = ("Background: Delirium is common in older inpatients and often missed. Methods: We followed 412 patients for "
            "30 days. Results: One in five developed delirium. Conclusion: A short bedside test finds most of them.")


def _page(content, meta, og="https://www.frontiersin.org/journals/medicine/articles/10.3389/fmed.2025.1692433/full"):
    return f"""<html><head><title>Frontiers | Commentary: delirium</title>
<meta property="og:url" content="{og}"/><meta property="og:site_name" content="Frontiers"/>
<meta name="citation_title" content="Commentary: delirium"/><meta name="citation_author" content="Ada Byron"/>
<meta name="citation_abstract" content="{meta}"/><meta name="description" content="{meta[:157]}..."/></head>
<body><main class="ArticleDetailsV4"><h1 class="ArticleDetailsV4__main__title">Commentary: delirium</h1>
<div class="PeopleList"><p class="PeopleListItem__name">Ada Byron<sup>1</sup></p></div>
{content}</main></body></html>"""


def _article(inner):
    return f'<div class="ArticleContent">{inner}<div><h2>References</h2><p>1. Smith J. Delirium.</p></div>' \
           f'<div><h2>Summary</h2><p>Keywords: delirium</p></div></div>'


BODY_HTML = f"<div><h2>1 Introduction</h2><p>{PARAS[0]}</p><p>{PARAS[1]}</p></div>"


def _abstract(html, url=URL):
    return parse_page(html.encode(), "doi", url)["abstract"]


def test_body_in_the_abstract_tag_is_no_abstract():
    assert _abstract(_page(_article(BODY_HTML), BODY)) is None


def test_the_article_keeps_its_authors():
    out = parse_page(_page(_article(BODY_HTML), BODY).encode(), "doi", URL)
    assert [a["name"] for a in out["authors"]] == ["Ada Byron"]


def test_a_printed_abstract_stays():
    html = _page(_article(f'<div id="h1"><h2>Abstract</h2><p>{ABSTRACT}</p></div>{BODY_HTML}'), ABSTRACT)
    assert _abstract(html) == ABSTRACT


def test_a_page_without_the_article_text_keeps_its_tag():
    # nothing on the page says whether the article prints an abstract
    assert _abstract(_page("", ABSTRACT)) == ABSTRACT


def test_another_site_with_the_same_class_names_keeps_its_tag():
    html = _page(_article(BODY_HTML), ABSTRACT, og="https://journal.example.org/articles/1")
    assert _abstract(html, "https://doi.org/10.5555/1") == ABSTRACT

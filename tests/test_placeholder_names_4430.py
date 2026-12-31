"""Placeholder author names (oxjob #4430, ZD 31802): TU Delft's record pages (repository.tudelft.nl/record/uuid:...)
print every citation_author as "None, None" while the repository's OAI feed names the authors, so 3,950 works served
'None, None' seats on fake 'None None' profiles. A name made only of empty-value words is no name; a person whose
surname or given name is one of those words keeps it. Markup cut from the page of uuid:f816f6f0-29cc-4268-9433-894c65701827."""
from parseland_lib.parse import _is_placeholder_name, parse_page

TUDELFT_HEAD = (
    '<meta name="citation_title" content="Soundscape Assessment at a University Campus in Detmold, Germany" />'
    '<meta name="citation_publication_date" content="2023" />'
    '<meta name="citation_author" content="None, None">' * 7
    + '<meta name="citation_pdf_url" content="/file/File_ef364873-6fc0-4371-86be-5104d855be4a" />'
)


def authors(head, ns="pmh", url=None):
    html = f'<html><head><meta charset="utf-8"/>{head}</head><body></body></html>'
    return [a["name"] for a in parse_page(html.encode(), ns, url)["authors"] or []]


def test_tudelft_record_page_of_none_none_tags_has_no_byline():
    url = "https://repository.tudelft.nl/record/uuid:f816f6f0-29cc-4268-9433-894c65701827"
    assert authors(TUDELFT_HEAD, "pmh", url) == []
    assert authors(TUDELFT_HEAD, "doi", url) == []


def test_placeholder_entries_leave_the_real_names_in_order():
    head = ('<meta name="citation_title" content="A paper" />'
            '<meta name="citation_author" content="Henk Koppelaar">'
            '<meta name="citation_author" content="null, null">'
            '<meta name="citation_author" content="Peyman Nasehpour">'
            '<meta name="citation_author" content="undefined undefined">')
    assert authors(head) == ["Henk Koppelaar", "Peyman Nasehpour"]


def test_placeholder_rule():
    for name in ("None, None", "None None", "None", "NULL, NULL", "null", "undefined, undefined", "nan, nan", "NaN NaN",
                 "None. None", " None ,None "):
        assert _is_placeholder_name(name), name
    # every word must be a placeholder word: a real given name or surname beside one keeps the person
    for name in ("None, John", "Ana Null", "Nan Nan", "Nan, Li", "Li Nan", "NAN", "Nonet, A.", "Nullmeyer, R.",
                 "", "  ", ",", "Undefined Behaviour Research Group"):
        assert not _is_placeholder_name(name), name

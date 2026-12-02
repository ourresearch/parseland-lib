"""JAMA Network author notes (oxjob #2816): pages before ~2000 print the affiliation only in .meta-author-notes."""
import pytest
from bs4 import BeautifulSoup

from parseland_lib.publisher.parsers.ama import AMA


def page(names, notes, institution=None):
    metas = "".join(f'<meta name="citation_author" content="{n}"/>' for n in names)
    if institution:
        metas += f'<meta name="citation_author_institution" content="{institution}"/>'
    blocks = "".join(f'<div class="authorInfo">{n}</div>' for n in notes)
    return BeautifulSoup(
        f'<html><head><link rel="canonical" href="https://jamanetwork.com/journals/jama/article-abstract/1"/>{metas}</head>'
        f'<body><span class="wi-fullname">{names[0]}</span><div class="meta-author-notes">{blocks}</div></body></html>', "lxml")


def affiliations(names, notes, **kw):
    parser = AMA(page(names, notes, **kw))
    assert parser.is_publisher_specific_parser()
    return [a["affiliations"] for a in parser.parse()["authors"]]


def test_shared_note_goes_to_every_author_and_takes_its_place():
    # 10.1001/jama.1924.02660220037012
    assert affiliations(["RALPH PEMBERTON", "F. A. CAJORI"], [
        "PHILADELPHIA", "From the Laboratory of Clinical Chemistry, Presbyterian Hospital."
    ]) == [["Laboratory of Clinical Chemistry, Presbyterian Hospital, PHILADELPHIA"]] * 2
    # the place is not added to a note that already says where it is (10.1001/archpedi.1944.02020090027005)
    assert affiliations(["A. SMITH"], [
        "MADISON, WIS.", "From the Department of Pediatrics, Tulane University of Louisiana School of Medicine, New Orleans."
    ]) == [["Department of Pediatrics, Tulane University of Louisiana School of Medicine, New Orleans"]]


def test_named_notes_are_split_by_surname():
    # 10.1001/archneur.1983.04050110070012 (the note is printed twice on some pages)
    note = ("From the Departments of Neurology (Drs Kelemen and Munsat and Ms Hedlund) and Hematology (Drs Orlin and "
            "Berkman), Tufts-New England Medical Center, Boston. Dr Orlin is now with Yale University, New Haven, Conn.")
    neuro = ["Department of Neurology, Tufts-New England Medical Center, Boston"]
    hema = ["Department of Hematology, Tufts-New England Medical Center, Boston"]
    assert affiliations(["John Kelemen", "Winnie Hedlund", "Jerome B. Orlin", "Eugene M. Berkman", "Theodore L. Munsat"],
                        [note, note]) == [neuro, neuro, hema, hema, neuro]


def test_initials_tell_two_authors_of_one_surname_apart():
    # 10.1001/archotol.1972.00770090220010
    note = ("From the Department of Ophthalmology, Columbia-Presbyterian Medical Center (Drs. D. Abramson and Coleman) and "
            "the Department of Otolaryngology, Mount Sinai Hospital School of Medicine (Dr. A. Abramson), New York.")
    eye, ear = affiliations(["David H. Abramson", "Allan L. Abramson"], ["New York", note])
    assert eye[0].startswith("Department of Ophthalmology, Columbia-Presbyterian Medical Center")
    assert ear[0].startswith("Department of Otolaryngology, Mount Sinai Hospital")


def test_a_shared_institution_between_two_groups_stays_with_the_first():
    # 10.1001/jama.1978.03280410053019
    note = ("From the Department of Surgery and Medicine (Drs Foster and O'Toole), Medford Clinic, Medford, Ore, and the "
            "Departments of Surgery (Dr Foster) and Medicine (Dr O'Toole), University of Oregon, Portland.")
    foster, otoole = affiliations(["Paul D. Foster", "Richard D. O'Toole"], [note])
    assert foster == ["Department of Surgery and Medicine, Medford Clinic, Medford, Ore",
                      "Department of Surgery, University of Oregon, Portland"]
    assert otoole[1] == "Department of Medicine, University of Oregon, Portland"


def test_one_note_each_in_order():
    # 10.1001/jama.1987.03400050055025 and 10.1001/archotol.1926.00590010174009
    assert affiliations(["Harold I. Goldberg", "David I. Cohen"], [
        "Harborview Medical Center Seattle", "Mount Sinai School of Medicine New York"
    ]) == [["Harborview Medical Center Seattle"], ["Mount Sinai School of Medicine New York"]]
    assert affiliations(["O. C. SMITH", "GEORGE E. SHAMBAUGH"], ["JACKSONVILLE, ILL.; CHICAGO"]) == [
        ["JACKSONVILLE, ILL."], ["CHICAGO"]]


@pytest.mark.parametrize("names, notes", [
    (["A. One", "B. Two"], ["Professor of Chemistry, State College San Diego, Calif."]),  # whose?
    (["A. One", "B. Two", "C. Three"], ["Oregon State University Corvallis", "Philomath Clinic Philomath, Ore"]),
    (["A. One"], ["Not Available"]),
    (["A. One"], ["The William Allen Pusey Memorial Lecture, 1960."]),
    (["A. One"], []),
])
def test_notes_that_do_not_say_whose_give_nothing(names, notes):
    assert affiliations(names, notes) == [[] for _ in names]


def test_meta_tag_affiliations_win():
    assert affiliations(["A. One"], ["From the Mayo Clinic, Rochester, Minn."], institution="Yale University") == [["Yale University"]]

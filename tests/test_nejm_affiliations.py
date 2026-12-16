"""NEJM's affiliation statement, per author (oxjob #3466).

The statements are copied from stored NEJM pages (16 Dec 2026, #3466 EXPLORE § 9). NEJM prints one statement for the
byline with each author's initials after their places; the old splitter gave LASTE (10.1056/NEJMoa2314063) 42 of 60
authors, several with another author's hospital, and the current template's pages (section.core-affiliations) none.
"""
from parseland_lib.parse import parse_page
from parseland_lib.publisher.parsers.nejm_affiliations import affiliations_for, split_statement

LASTE = ("From the Department of Neuroradiology, Hôpital Gui de Chauliac, Montpellier (V.C.), the Departments of "
         "Neurology (J.F. Albucher) and Neuroradiology (C. Cognard), Hôpital Pierre Paul Riquet, and Toulouse Clinical "
         "Investigations Centers 1436 (J.F. Albucher, C. Cognard), Toulouse, the Departments of Neurology (H.H.) and "
         "Neuroradiology (N.N.), Hôpital Salengro, and the Department of Biostatistics, Centre Hospitalier "
         "Universitaire (CHU) Lille (A.D., J.L.), Lille — all in France; Cooper Neurological Institute and Cooper "
         "Medical School of Rowan University, Camden, NJ (T.G.J.); and the Department of Neurology, University of "
         "Southern California (N.S.), and the Department of Neurology, UCLA (D.S.L.) — both in Los Angeles.")
LASTE_NAMES = ["Vincent Costalat", "Tudor G. Jovin", "J.F. Albucher", "Christophe Cognard", "Hilde Henon",
               "Nasreddine Nouri", "Alain Duhamel", "Julien Labreuche", "Nerses Sanossian", "David S. Liebeskind"]


def test_each_author_gets_only_their_places():
    got = affiliations_for(LASTE_NAMES, LASTE)
    assert got["Vincent Costalat"] == ["Department of Neuroradiology, Hôpital Gui de Chauliac, Montpellier, France"]
    assert got["J.F. Albucher"] == ["Department of Neurology, Hôpital Pierre Paul Riquet, Toulouse, France",
                                    "Toulouse Clinical Investigations Centers 1436, Toulouse, France"]
    assert got["Hilde Henon"] == ["Department of Neurology, Hôpital Salengro, Lille, France"]
    assert got["Julien Labreuche"] == [
        "Department of Biostatistics, Centre Hospitalier Universitaire (CHU) Lille, Lille, France"]
    assert got["Tudor G. Jovin"] == [
        "Cooper Neurological Institute and Cooper Medical School of Rowan University, Camden, NJ"]
    assert got["David S. Liebeskind"] == ["Department of Neurology, UCLA, Los Angeles"]


def test_departments_list_and_shared_organization():
    text = ("From the Departments of Urology (W.S.M.), Medicine (M.D.M.), Radiology (P.R.M.), and Pathology (K.B.) and "
            "the Division of Nephrology (N.E.T.-R.), Massachusetts General Hospital; and the Departments of Urology "
            "(W.S.M.), Medicine (N.E.T.-R., M.D.M.), Radiology (P.R.M.), and Pathology (K.B.), Harvard Medical School.")
    got = affiliations_for(["McDougal, W. Scott", "Tolkoff-Rubin, Nina E.", "Michaelson, M. Dror"], text)
    assert got["Tolkoff-Rubin, Nina E."] == ["Division of Nephrology, Massachusetts General Hospital",
                                             "Department of Medicine, Harvard Medical School"]
    assert got["Michaelson, M. Dror"] == ["Department of Medicine, Massachusetts General Hospital",
                                          "Department of Medicine, Harvard Medical School"]


def test_a_city_closes_the_places_before_it():
    text = ("From the Institute of Tropical Medicine, Antwerp (J.G.), Médecins sans Frontières, Brussels (A.A.) — all in "
            "Belgium; Aix Marseille University (X.L., P.G.), and Institut Hospitalo-Universitaire Méditerranée Infection "
            "(X.L.), Marseille, Etablissement Français du Sang, La Plaine Saint Denis (P.G.) — all in France.")
    got = affiliations_for(["Johan van Griensven", "Annick Antierens", "Xavier de Lamballerie", "Pierre Gallian"], text)
    assert got["Annick Antierens"] == ["Médecins sans Frontières, Brussels, Belgium"]
    assert got["Pierre Gallian"] == ["Aix Marseille University, Marseille, France",
                                     "Etablissement Français du Sang, La Plaine Saint Denis, France"]


def test_a_place_list_ending_all_in_a_city():
    text = ("From the Departments of Medicine (T.E.S.) and the Critical Care Medicine Programme (T.E.S., M.O.M.), "
            "University of Toronto; Wellesley Central Hospital (T.E.S.); and St. Joseph's Health Centre (T.S.R.) — all in "
            "Toronto; and the Department of Medicine, University of Ottawa, Ottawa, Ont. (R.V.H.). Address reprint "
            "requests to Dr. Stewart at Wellesley Central Hospital, Rm. 245, Toronto, ON M4Y 1J3, Canada.")
    got = affiliations_for(["Stewart, Thomas E.", "Meade, Maureen O.", "Rogovein, Ted S.", "Hodder, Richard V."], text)
    assert got["Meade, Maureen O."] == ["Critical Care Medicine Programme, University of Toronto, Toronto"]
    assert got["Stewart, Thomas E."][-1] == "Wellesley Central Hospital, Toronto"
    assert got["Hodder, Richard V."] == ["Department of Medicine, University of Ottawa, Ottawa, Ont."]


def test_initials_two_authors_share_go_to_neither():
    text = ("From Ohio State University, Columbus (M.F., G.A.C.); and the University of Ferrara, Ferrara, Italy (M.F.).")
    got = affiliations_for(["Ferracin, Manuela", "Fabbri, Muller", "Calin, George A."], text)
    assert "Ferracin, Manuela" not in got and "Fabbri, Muller" not in got
    assert got["Calin, George A."] == ["Ohio State University, Columbus"]


def test_initials_nejm_writes_for_hard_names():
    text = ("From the Leiden University Medical Center, Leiden (B.M.D.F-.F., H.M.B.-R.), and the University of Turku, "
            "Turku (V. N.-P., C.L.), and Gamal Abdel Nasser University of Conakry, Conakry (N.M.), and the Hospital Clínic "
            "(J.K.-M.), and the Medical University of South Carolina, Charleston (J.K.).")
    names = ["Blandine M.D. Franke-Fayard", "Helena M. de Bes-Roeleveld", "Nieminen-Pihala, Vappu",
             "Liu, Chang-gong", "Magassouba, N’Faly", "Knight-Madden, Jennifer", "Kanter, Julie", "Bianco, Suzy D.C."]
    got = affiliations_for(names, text)
    for name in names[:5]:
        assert got.get(name), name
    assert got["Knight-Madden, Jennifer"] == ["Hospital Clínic"]
    assert got["Kanter, Julie"] == ["Medical University of South Carolina, Charleston"]


def test_statement_with_no_initials_is_everyones_without_the_reprint_address():
    text = ("* From the Division of Pediatrics, Montefiore Hospital and Medical Center, and the Department of Pediatrics, "
            "Albert Einstein College of Medicine (address reprint requests to Dr. Litt at the Department of Pediatrics, "
            "Montefiore Hospital and Medical Center, 111 E. 210 St., Bronx, N.Y. 10467).")
    got = affiliations_for(["Litt, Iris F.", "Cohen, Michael I."], text)
    assert got["Cohen, Michael I."] == ["Division of Pediatrics, Montefiore Hospital and Medical Center, and the "
                                        "Department of Pediatrics, Albert Einstein College of Medicine"]


def test_titles_ranks_and_correspondents_are_no_affiliation():
    assert affiliations_for(["Buck, Robert W."], "Secretary") == {}
    assert affiliations_for(["Zaret, Barry L."], "USAF, MC") == {}
    assert affiliations_for(["Thorn, George W."], "Genetics") == {}


def test_a_place_line_is_kept_for_its_country():
    assert affiliations_for(["Lister, John"], "LONDON, ENGLAND") == {"Lister, John": ["LONDON, ENGLAND"]}
    assert affiliations_for(["Greenberg, Daniel S."], "Washington, DC 20015") == {
        "Greenberg, Daniel S.": ["Washington, DC 20015"]}
    assert affiliations_for(["Steinbrook, Robert"],
                            "Dr. Steinbrook ( [email protected] ) is a national correspondent for the Journal .") == {}
    assert affiliations_for(["Laine, Christine M."], "The authors' affiliations are listed in the Appendix.") == {}


def test_perspective_lines_go_to_their_author():
    text = ("Dr. Peacock is the director of the Division of Human Development and Disabilities, National Center on Birth "
            "Defects and Developmental Disabilities, CDC, Atlanta; Dr. Iezzoni is the director of the Mongan Institute "
            "for Health Policy, Massachusetts General Hospital, and a professor of medicine at Harvard Medical School — "
            "both in Boston; and Mr. Harkin is a former U.S. senator from Iowa.")
    got = affiliations_for(["Peacock, Georgina", "Iezzoni, Lisa I.", "Harkin, Thomas R."], text)
    assert got["Peacock, Georgina"] == ["Division of Human Development and Disabilities, National Center on Birth "
                                        "Defects and Developmental Disabilities, CDC, Atlanta"]
    assert got["Iezzoni, Lisa I."][0].startswith("Mongan Institute for Health Policy, Massachusetts General Hospital")
    assert "Harkin, Thomas R." not in got


def test_split_keeps_marker_after_both_in():
    units = split_statement("From the Department of Population Medicine, Harvard Medical School, and the Department of "
                            "Medicine, Brigham and Women’s Hospital — both in Boston (M.K., C.R.).")
    assert units == [("Department of Population Medicine, Harvard Medical School, Department of Medicine, Brigham and "
                      "Women’s Hospital, Boston", "M.K., C.R.")]


def _current_template(authors_html, affiliations_html, names):
    creators = "".join(f'<meta name="dc.Creator" content="{n}"/>' for n in names)
    return (f'<html><head><meta property="og:url" content="https://www.nejm.org/doi/full/10.1056/NEJMoa2314063"/>'
            f'<meta name="dc.Title" content="A trial"/>{creators}</head><body><section class="core-authors">'
            f'{authors_html}</section><section class="core-affiliations"><h4>Affiliations</h4>{affiliations_html}'
            f'</section></body></html>')


def _person(given, family, labels=""):
    sup = "".join(f'<sup class="xref"><span property="affiliation" typeof="Organization">{l}</span></sup>'
                  for l in labels)
    return (f'<span property="author" typeof="Person"><span property="givenName">{given}</span> '
            f'<span property="familyName">{family}</span>, <span property="honorificSuffix">M.D.</span>{sup}</span>, ')


def _affs(html):
    r = parse_page(html.encode(), "doi", "https://www.nejm.org/doi/full/10.1056/NEJMoa2314063")
    return {a["name"]: [x["name"] for x in a["affiliations"]] for a in r["authors"]}


def test_current_template_statement():
    html = _current_template(
        _person("Vincent", "Costalat") + _person("Hilde", "Henon"),
        '<div property="affiliation" typeof="Organization"><span property="name">From the Department of '
        'Neuroradiology, Hôpital Gui de Chauliac, Montpellier (V.C.), the Department of Neurology, Hôpital Salengro, '
        'Lille (H.H.) — all in France.</span></div>', ["Vincent Costalat", "Hilde Henon"])
    got = _affs(html)
    assert got["Vincent Costalat"] == ["Department of Neuroradiology, Hôpital Gui de Chauliac, Montpellier, France"]
    assert got["Hilde Henon"] == ["Department of Neurology, Hôpital Salengro, Lille, France"]


def test_current_template_numbered_letter():
    html = _current_template(
        _person("Kao-Ping", "Chua") + _person("Kao-Ping", "Chua", "1") + _person("Rena M.", "Conti", "2"),
        '<div property="affiliation" typeof="Organization"><sup class="label">1</sup><span property="name">'
        'University of Michigan Medical School, Ann Arbor, MI <br/><a href="/cdn-cgi/l/email-protection#80e3">'
        '<span class="__cf_email__" data-cfemail="2a49">[email&#160;protected]</span></a></span></div>'
        '<div property="affiliation" typeof="Organization"><sup class="label">2</sup><span property="name">'
        'Boston University Questrom School of Business, Boston, MA</span></div>', ["Kao-Ping Chua", "Rena M. Conti"])
    got = _affs(html)
    assert got["Kao-Ping Chua"] == ["University of Michigan Medical School, Ann Arbor, MI"]
    assert got["Rena M. Conti"] == ["Boston University Questrom School of Business, Boston, MA"]


def test_a_meeting_note_after_the_statement_is_cut():
    text = ("From the departments of Pediatrics and Pharmacology, Case Western Reserve University School of Medicine "
            "(address reprint requests to Dr. Polmar at 2103 Adelbert Rd., Cleveland, OH 44106). Portions of this "
            "material were presented at the annual meeting of the American Pediatric Society, St. Louis, MO, 1976.")
    assert affiliations_for(["Polmar, Stephen H."], text) == {
        "Polmar, Stephen H.": ["Departments of Pediatrics and Pharmacology, Case Western Reserve University School of "
                               "Medicine"]}


def test_another_publisher_on_the_same_template_is_left_alone():
    html = _current_template(
        _person("Vincent", "Costalat") + _person("Hilde", "Henon"),
        '<div property="affiliation" typeof="Organization"><span property="name">From the Department of '
        'Neuroradiology, Montpellier (V.C.), the Department of Neurology, Lille (H.H.).</span></div>'
        '<a href="https://www.nejm.org/doi/full/10.1056/NEJMoa1">cited</a>', ["Vincent Costalat", "Hilde Henon"])
    html = html.replace("https://www.nejm.org/doi/full/10.1056/NEJMoa2314063", "https://ascopubs.org/doi/10.1200/JCO.1")
    r = parse_page(html.encode(), "doi", "https://ascopubs.org/doi/10.1200/JCO.1")
    assert all(not a["affiliations"] for a in r["authors"])

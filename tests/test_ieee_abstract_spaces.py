"""IEEE's og:description abstract keeps the spaces IEEE prints around its inline tags (oxjob #3699).

IEEE puts a line break before each tag and after each closing tag. The old cleaner dropped every tag together with the
whitespace on both sides, so ~8% of IEEE abstracts read "SF6gas", "costs$x$cycles", lost text after a "<" that is not
a tag ("p < 0.05"), or ended with the "<<ETX>>" marker's ">". Inputs below are cut from stored IEEE pages.
"""
import pytest
from bs4 import BeautifulSoup

from parseland_lib.publisher.parsers.ieee import IEEE

NS = ' xmlns:mml="http://www.w3.org/1998/Math/MathML" xmlns:xlink="http://www.w3.org/1999/xlink"'


@pytest.mark.parametrize("raw, expected", [
    # 10.1109/mei.2016.7527121
    (f"may be generated in SF\n<sub{NS}>6</sub>\n gas insulated switchgear",
     "may be generated in SF6 gas insulated switchgear"),
    # 10.1109/led.2026.3745604
    (f"which is filled with Al<sub{NS}>2</sub>O<sub{NS}>3</sub> as an insulating material",
     "which is filled with Al2O3 as an insulating material"),
    # 10.1109/access.2022.3218646
    (f"features in the 1\n<sup{NS}>st</sup>\n and 2\n<sup{NS}>nd</sup>\n levels/stages, respectively.",
     "features in the 1st and 2nd levels/stages, respectively."),
    # 10.1109/tai.2021.3104789
    ("The intersection of <i>evolutionary robotics</i>, <i>artificial life</i>, and <i>embodied AI</i> presents",
     "The intersection of evolutionary robotics, artificial life, and embodied AI presents"),
    # 10.1109/tit.2013.2259138
    ('stabilizer codes \n<formula formulatype="inline"><tex Notation="TeX">$[[n,k,3]]$</tex> </formula>\n of distance 3',
     "stabilizer codes $[[n,k,3]]$ of distance 3"),
    # 10.1109/pvsc.2011.6186337: punctuation after a tag stays attached
    (f"density (J\n<sub{NS}>sc</sub>\n) beyond, of 2.78 × 10\n<sup{NS}>-3</sup>\n °C\n<sup{NS}>-1</sup>\n, an",
     "density (Jsc) beyond, of 2.78 × 10-3 °C-1, an"),
    # the case the old cleaner was written for: a line-broken subscript reads without a space
    (f"few-layer MoS\n<sub{NS}>2</sub>\n FETs and 10\n<sup{NS}>18</sup>\n cm\n<sup{NS}>-3</sup>\n were",
     "few-layer MoS2 FETs and 1018 cm-3 were"),
    # 10.1109/access.2023.3319400: a "<" that opens no tag is text
    (f"significance (\n<italic{NS}>p</i>\n < 0.05, one-tailed \n<italic{NS}>t</i>\n-test). Furthermore",
     "significance (p < 0.05, one-tailed t-test). Furthermore"),
    # 10.1109/61.400858: the old end-of-text marker
    (f"and the switching losses.<\n<ETX{NS}>&gt;</ETX>", "and the switching losses."),
    # 10.1109/18.79923: the same marker as bare text, in an abstract with a real "<" (k<n)
    ("codes of rates R=k/n, 4<n<10, are found. The new codes found are presented in tables.<<ETX>>",
     "codes of rates R=k/n, 4<n<10, are found. The new codes found are presented in tables."),
])
def test_clean_abstract_keeps_ieee_spaces(raw, expected):
    assert IEEE._clean_abstract(raw) == expected


def test_og_description_read_from_the_page():
    html = ('<html><head><link rel="canonical" href="https://ieeexplore.ieee.org/document/7527121"/>'
            '<meta property="og:description" content="may be generated in SF\n&lt;sub xmlns:mml=&quot;'
            'http://www.w3.org/1998/Math/MathML&quot;&gt;6&lt;/sub&gt;\n gas insulated switchgear (GIS)."/>'
            '</head><body></body></html>')
    assert IEEE(BeautifulSoup(html, "lxml")).get_abstract() == "may be generated in SF6 gas insulated switchgear (GIS)."

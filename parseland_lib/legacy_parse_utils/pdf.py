import re
import unicodedata
from urllib.parse import urlparse, urljoin


from parseland_lib.legacy_parse_utils.strings import decode_escaped_href, \
    normalized_strings_equal, strip_jsessionid_from_url, get_tree

repo_dont_scrape_list = [
    "ncbi.nlm.nih.gov",
    "europepmc.org",
    "/europepmc/",
    "pubmed",
    "elar.rsvpu.ru",  # these ones based on complaint in email
    "elib.uraic.ru",
    "elar.usfeu.ru",
    "elar.urfu.ru",
    "elar.uspu.ru"]


class DuckLink(object):
    """A link found somewhere other than an <a> element's own attributes (meta tag, script, button, a pdf-download
    container). find_pdf_link reads these beside lxml <a> elements, so a DuckLink answers the element questions it
    asks: no child images, no attributes. Without them, an OJS PDF-viewer page whose download link sits in a
    pdf-download container with a non-English label errored the whole page (Sentry PARSELAND-4; oxjob #1809).
    """

    def __init__(self, href, anchor):
        self.href = href
        self.anchor = anchor
        self.attrib = {}

    def findall(self, path):
        return []


def transform_pdf_url(url, html_str):
    transformations = [
        (r'(https?://[\w\.]*onlinelibrary\.wiley\.com/doi/)pdf(/.+)',
         r'\1pdfdirect\2'),
        (r'(^https?://drops\.dagstuhl\.de/.*\.pdf)/$', r'\1'),
        (r'^(https?://repository\.ubn\.ru\.nl/bitstream/)(\d+.*\.pdf)$',
         r'\1handle/\2'),
        (r'^http://(journal\.nileuniversity\.edu\.ng/?.*)',
         r'https://\1'),
        (r'^http://virginialibrariesjournal\.org//articles',
         r'http://virginialibrariesjournal.org/articles'),
        (r'^http://www.(ecologyandsociety.org/.*.pdf)',
         r'https://www.\1'),
        (r'^https?://recyt\.fecyt\.es/index\.php/EPI/article/view/',
         lambda m: m.group(0).replace('/article/view/',
                                      '/article/download/')),
        (r'^https?://(www\.)?mitpressjournals\.org/doi/full/10\.',
         lambda m: m.group(0).replace('/doi/full/', '/doi/pdf/')),
        (r'^https?://(www\.)?journals\.uchicago\.edu/doi/full/10\.',
         lambda m: m.group(0).replace('/doi/full/', '/doi/pdf/')),
        (r'^https?://(www\.)?ascopubs\.org/doi/full/10\.',
         lambda m: m.group(0).replace('/doi/full/', '/doi/pdfdirect/')),
        (r'^https?://(www\.)?ahajournals\.org/doi/reader/10\.',
         lambda m: m.group(0).replace('/doi/reader/', '/doi/pdf/')),
        (r'^https?://(www\.)?journals\.sagepub\.com/doi/reader/10\.',
         lambda m: m.group(0).replace('/doi/reader/', '/doi/pdf/')),
        (r'^https?://(www\.)?tandfonline\.com/doi/epdf/10\.',
         lambda m: m.group(0).replace('/doi/epdf/', '/doi/pdf/')),
        (r'^https?://(www\.)?ajronline\.org/doi/epdf/10\.',
         lambda m: m.group(0).replace('/doi/epdf/', '/doi/pdf/')),
        (r'^https?://(www\.)?pubs\.acs\.org/doi/epdf/10\.',
         lambda m: m.group(0).replace('/doi/epdf/', '/doi/pdf/')),
        (r'^https?://(www\.)?royalsocietypublishing\.org/doi/epdf/10\.',
         lambda m: m.group(0).replace('/doi/epdf/', '/doi/pdf/')),
        (r'^https?://(www\.)?onlinelibrary\.wiley\.com/doi/epdf/10\.',
         lambda m: m.group(0).replace('/epdf/', '/pdfdirect/')),
        (r'^https?://(journals\.)?healio\.com/doi/epdf/10\.',
         lambda m: m.group(0).replace('/doi/epdf/', '/doi/pdf/')),
        (r'^https?://(pubs\.)?rsna\.org/doi/epdf/10\.',
         lambda m: m.group(0).replace('/doi/epdf/', '/doi/pdf/')),
    ]

    for pattern, replacement in transformations:
        if callable(replacement):
            url = replacement(re.match(pattern, url))
        else:
            url = re.sub(pattern, replacement, url)

    # Handle Nature PDFs
    if url.startswith(
            'https://www.nature.com/articles/') and url.endswith(
            '.pdf'):
        reference_pdf = re.sub(r'\.pdf$', '_reference.pdf', url)
        if reference_pdf in html_str:
            return reference_pdf

    return url


# Hosts whose pages carry a licence statement that is not the article's own: a site-wide
# footer ("content of this site is licensed CC BY"), a DOI-independent shell page, a
# metadata aggregator, or a publisher whose licence text is known to be wrong. A licence
# scraped from these hosts is discarded; the registered (Crossref/feed) licence stands.
UNTRUSTED_LICENSE_HOSTS = (
    'indianjournalofmarketing.com',
    'rnajournal.cshlp.org',
    'press.umich.edu',
    'genome.cshlp.org',
    'medlit.ru',
    'journals.eco-vector.com',
    'alife-robotics.co.jp',
    'un-pub.eu',
    'zniso.fcgie.ru',
    'molbiolcell.org',
    'jcog.com.tr',
    'aimsciences.org',
    'soed.in',
    'berghahnjournals.com',
    'ojs.ual.es',
    'cjc-online.ca',
    # 2026-09-10: site-wide footer / shell-page licences on paywalled content
    'scientific.net',        # Trans Tech: footer "for open access content ... CC-BY" on every page
    'schwabeonline.ch',      # Schwabe: DOI-independent elibrary shell page with a CC BY badge
    'indianjournals.com',    # Diva: pages marked Paid parse as cc-by
    'crossref.org',          # defunct-DOI page and the multiple-resolution chooser (site licence CC BY)
    'doaj.org',              # DOAJ article pages carry the DOAJ site licence (CC BY-SA), not the article's
)


# Whole-site open-access publishers that state their licence once, in the site footer, for every article they serve,
# with no per-article statement and no licence in Crossref. On these hosts the footer IS the article's licence, so the
# footer rule in page_potential_license_text() does not apply (oxjob #1792, 14 Nov 2026: a re-parse under that rule
# dropped IJISRT's cc-by-nc from 10,764 pages and Juniper's cc-by from 4,469, turning gold and hybrid works bronze).
# Add a host only when every article on it is open under the footer's licence.
SITE_LICENSE_HOSTS = (
    'ijisrt.com',             # <footer>: "This work is licensed under a Creative Commons Attribution-NonCommercial 4.0 ..."
    'juniperpublishers.com',  # "Open Access by Juniper Publishers is licensed under a Creative Commons Attribution 4.0 ..."
    # #2239, round 3: the same rule, each host checked against its labelled pages (all agree) and the stored licences
    'doi.nilu.no',            # EBAS datasets: "EBAS data is licensed under CC BY 4.0" (the site: "All rights reserved")
    'clausiuspress.com',      # "All published work is licensed under a Creative Commons Attribution 4.0 International License."
    # OEBL biographies: "Text: Creative Commons BY-NC-SA 3.0 AT". Harvested from hw.oeaw.ac.at / epub.oeaw.ac.at with
    # no stored URL: the host then comes from the page's <meta name="DC.Identifier" content="https://www.biographien.ac.at">,
    # the first http-valued meta tag, which is the last resort of the callers' get_base_url_from_soup().
    'biographien.ac.at',
    # #2239, round 7 (charter § 6, 17 Nov 2026 08:20, rule 4): each host checked on its own
    'eve.gd',                 # a one-author blog (Rogue Scholar DOIs): "all material on this site is licensed under CC BY 4.0"
    'wals.info',              # "WALS Online ... is licensed under CC BY 4.0": the dataset, each record a page of it
)
# One more whole-site host is not on the list because its footer names a licence per year of publication:
# aclanthology.org, read by acl_anthology_license_text() (version_and_license.py).


def _url_host(url):
    return (urlparse(url).hostname or url.split('//')[-1].split('/')[0]).lower()


def _host_in(url, hosts):
    hostname = _url_host(url)
    return any(hostname == host or hostname.endswith('.' + host) for host in hosts)


# Parts of a whole-site host whose items are not the site's own work (#2239, round 7): wals.info's reference database
# (/refdb/record/<ref>, OAI set oai:refdb.wals.info) describes other authors' publications ("Redden et al. 1963"), which
# WALS's footer does not license; the charter's test (ee51803) is that the work is one of the items the footer licenses.
_SITE_LICENSE_EXCEPT = (('wals.info', '/refdb/'),)


def site_license_covers_articles(url):
    """True when the page's host licenses every article in its site footer (SITE_LICENSE_HOSTS)."""
    return bool(url) and _host_in(url, SITE_LICENSE_HOSTS) and not any(
        _host_in(url, (host,)) and part in (urlparse(url).path or '') for host, part in _SITE_LICENSE_EXCEPT)


def trust_publisher_license(url):
    if not url:
        return True  # Trust by default if no URL is provided

    hostname = _url_host(url)

    if _host_in(url, UNTRUSTED_LICENSE_HOSTS):
        return False

    if hostname.endswith('rupress.org'):
        # landing pages have license text like "available after 6 months under ..."
        # we don't need this for new articles because the licenses are in Crossref
        volume_no = re.findall(r'rupress\.org/jcb/[^/]+/(\d+)', url)
        try:
            if volume_no and int(volume_no[0]) < 217:
                # 217 is the first volume in 2018, before that we need the license text but the delay is now irrelevant
                return True
            else:
                # 2018 or later, ignore the license and get it from Crossref
                return False
        except ValueError:
            return False

    return True

def _transform_meta_pdf(link, page):
    if link and link.href:
        link.href = re.sub('(https?://[\w\.]*onlinelibrary.wiley.com/doi/)pdf(/.+)', r'\1pdfdirect\2', link.href)
        link.href = re.sub('(^https?://drops\.dagstuhl\.de/.*\.pdf)/$', r'\1', link.href)
        # https://repository.ubn.ru.nl/bitstream/2066/47467/1/47467.pdf ->
        # https://repository.ubn.ru.nl/bitstream/handle/2066/47467/1/47467.pdf
        link.href = re.sub(r'^(https?://repository\.ubn\.ru\.nl/bitstream/)(\d+.*\.pdf)$', r'\1handle/\2', link.href)
        link.href = re.sub(r'^http://(journal\.nileuniversity.edu\.ng/?.*)', r'https://\1', link.href)
        link.href = re.sub(r'^http://virginialibrariesjournal\.org//articles', r'http://virginialibrariesjournal.org/articles', link.href)
        link.href = re.sub(r'^http://www.(ecologyandsociety.org/.*.pdf)', r'https://www.\1', link.href)

        # preview PDF
        nature_pdf = re.match(r'^https?://www\.nature\.com(/articles/[a-z0-9-]*.pdf)', link.href)
        if nature_pdf:
            reference_pdf = re.sub(r'\.pdf$', '_reference.pdf',  nature_pdf.group(1))
            if reference_pdf in page:
                link.href = reference_pdf

    return link

# For repo landing page
def find_repo_version(page):
    if "accepted manuscript" in page:
        return "acceptedVersion"
    return "submittedVersion"


# bepress / Digital Commons pages name the PDF meta bepress_citation_pdf_url and often carry no plain citation_pdf_url
# (= https://pharesst.irsst.qc.ca/rapports-scientifique/175/, oxjob #937). The plain name wins when a page has both;
# either way the link's anchor is "<meta citation_pdf_url>", so the known-bad meta rules in is_known_bad_link apply.
_PDF_META_NAMES = ("citation_pdf_url", "bepress_citation_pdf_url")


def get_pdf_in_meta(page):
    if "citation_pdf_url" in page:

        tree = get_tree(page)
        if tree is not None:
            metas = tree.xpath("//meta")
            for wanted in _PDF_META_NAMES:
                for meta in metas:
                    meta_name = meta.attrib.get('name', None)
                    meta_property = meta.attrib.get('property', None)

                    if meta_name == wanted or meta_property == wanted:
                        if "content" in meta.attrib and (meta.attrib["content"] or "").strip():
                            href_val = meta.attrib["content"].strip()
                            if re.match(r'^https?:///', href_val, re.IGNORECASE):
                                continue
                            link = DuckLink(href=href_val, anchor="<meta citation_pdf_url>")
                            return _transform_meta_pdf(link, page)
        else:
            # backup if tree fails
            for wanted in _PDF_META_NAMES:
                regex = r'<meta name="{}" content="(.*?)">'.format(wanted)
                matches = [
                    m.strip() for m in re.findall(regex, page)
                    if m.strip() and not re.match(r'^https?:///', m.strip(), re.IGNORECASE)
                ]
                if matches:
                    link = DuckLink(href=matches[0], anchor="<meta citation_pdf_url>")
                    return _transform_meta_pdf(link, page)
    return None


_CC_SHORTHAND_KEYS = {"ccbyncnd", "ccbyncsa", "ccbynd", "ccbysa", "ccbync", "ccby"}
_CC_SHORTHAND_RE = re.compile(
    r'(?<![a-z0-9])cc[\s\-]*by(?:[\s\-]*nc)?(?:[\s\-]*(?:nd|sa))?(?![a-z0-9])', re.IGNORECASE)


# The family name and the short form without "CC", in words: "Licencia Creative Commons BY-NC-ND 4.0", an article's own
# licence block (#2239, round 8: revistas.cef.udima.es). Read as "CC BY-NC-ND". Capitals and a space after the family
# name, two terms or more: "Creative Commons by ..." is also plain English, and a file name such as
# "creative-commons-by-nc-nd-300x104.png" is a picture, not words.
_CC_FAMILY_SHORT_FORM = re.compile(r"(?i:creative\s+commons)\s+(BY(?:[\s\-](?:NC|ND|SA)){1,2})\b")


def find_normalized_license(text, is_dataset=False):
    if not text:
        return None
    if 'ommons BY' in text:
        text = _CC_FAMILY_SHORT_FORM.sub(r"CC \1", text)

    # "NonDerivative(s)" is "NoDerivatives": "Creative Commons Attribution-NonCommercial-NonDerivative 4.0" read as
    # cc-by-nc, the name cut short (#2239, round 6: an OJS journal's footer, revistas.ucr.ac.cr)
    normalized_text = text.replace(" ", "").replace("-", "").lower().replace("nonderiv", "noderiv")
    # Handle "Creative Commons License Attribution ..." where "license"/"licence" sits between family & condition
    normalized_text = normalized_text.replace("creativecommonslicenseattribution", "creativecommonsattribution")
    normalized_text = normalized_text.replace("creativecommonslicenceattribution", "creativecommonsattribution")

    # the lookup order matters
    # assumes no spaces, no dashes, and all lowercase
    # inspired by https://github.com/CottageLabs/blackbox/blob/fc13e5855bd13137cf1ef8f5e93883234fdab464/service/licences.py
    # thanks CottageLabs!  :)

    license_lookups = [
        ("koreanjpathol.org/authors/access.php", "cc-by-nc"),  # their access page says it is all cc-by-nc now
        ("elsevier.com/openaccess/userlicense", "publisher-specific-oa"),  #remove the - because is removed in normalized_text above
        ("pubs.acs.org/page/policy/authorchoice_termsofuse.html", "publisher-specific-oa"),
        ("/page/policy/authorchoice_termsofuse.html", "publisher-specific-oa"),
        ("openedition.org/12554", "publisher-specific-oa"),
        ("open.canada.ca/en/opengovernmentlicencecanada", "other-oa"),
        ("nationalarchives.gov.uk/doc/opengovernmentlicence", "other-oa"),

        ("creativecommons.org/licenses/byncnd", "cc-by-nc-nd"),
        ("creativecommonsattributionnoncommercialnoderiv", "cc-by-nc-nd"),
        ("attributionnoncommercialnoderivatives4.0", "cc-by-nc-nd"),
        ("attributionnoncommercialnoderivatives3.0", "cc-by-nc-nd"),
        ("/images/cc/byncnd.png", "cc-by-nc-nd"),
        ("ccbyncnd", "cc-by-nc-nd"),

        ("creativecommons.org/licenses/byncsa", "cc-by-nc-sa"),
        ("creativecommonsattributionnoncommercialsharealike", "cc-by-nc-sa"),
        ("/images/cc/byncsa.png", "cc-by-nc-sa"),
        ("ccbyncsa", "cc-by-nc-sa"),

        ("creativecommons.org/licenses/bynd", "cc-by-nd"),
        ("creativecommonsattributionnoderiv", "cc-by-nd"),
        ("/images/cc/bynd.png", "cc-by-nd"),
        ("ccbynd", "cc-by-nd"),

        ("creativecommons.org/licenses/bysa", "cc-by-sa"),
        ("creativecommonsattributionsharealike", "cc-by-sa"),
        ("/images/cc/bysa.png", "cc-by-sa"),
        ("ccbysa", "cc-by-sa"),

        ("creativecommons.org/licenses/bync", "cc-by-nc"),
        ("creativecommonsattributionnoncommercial", "cc-by-nc"),
        ("/images/cc/bync.png", "cc-by-nc"),
        ("ccbync", "cc-by-nc"),

        ("creativecommons.org/licenses/by", "cc-by"),
        ("creativecommonsattribution", "cc-by"),
        ("/images/cc/by.png", "cc-by"),
        ("ccby", "cc-by"),

        ("creativecommons.org/publicdomain/zero", "public-domain"),
        ("creativecommonszero", "public-domain"),

        ("creativecommons.org/publicdomain/mark", "public-domain"),
        ("publicdomain", "public-domain"),
        # the rights statement of digitised and extracted works (Plazi treatments, BHL scans): "No known copyright
        # restrictions apply." The label counts it as a public-domain statement (#2239, round 2: 2 of 2 dev pages)
        ("noknowncopyrightrestrictions", "public-domain"),
        ("workoftheunitedstatesgovernment", "public-domain"),
        ("believesthatthisitemisnotincopyright", "public-domain"),

        ("arxiv.orgperpetual", "publisher-specific-oa"),
        ("arxiv.orgnonexclusive", "publisher-specific-oa"),
        # ... and the same licence as arXiv's abstract pages link it (div.abs-license), which the two keys above never
        # matched: "arxiv.org/licenses/nonexclusive-distrib/1.0/", or "assumed-1991-2003/" for 1991-2003 papers, the
        # non-exclusive licence arXiv assumes for them (#2239, round 8b: none on every such page of two draws)
        ("arxiv.org/licenses/nonexclusivedistrib", "publisher-specific-oa"),
        ("arxiv.org/licenses/assumed19912003", "publisher-specific-oa"),
    ]

    if is_dataset:
        license_lookups += [
            ("mit", "mit"),
            ("gpl3", "gpl-3"),
            ("gpl2", "gpl-2"),
            ("gpl", "gpl"),
            ("apache2", "apache-2.0"),
        ]

    # The bare "cc by[-nc][-nd|-sa]" shorthands must stand as tokens in the ORIGINAL text.
    # Matching them as substrings of the space/hyphen-stripped text let base64 blobs and
    # random identifiers license a page (indianjournals.com: "...sheep rearers..." encodes
    # to "...ccbyzwfy..." -> cc-by, 2026-09).
    shorthands = set()
    for m in _CC_SHORTHAND_RE.finditer(text):
        shorthands.add(re.sub(r'[\s\-]', '', m.group(0)).lower())

    for (lookup, license) in license_lookups:
        if lookup in _CC_SHORTHAND_KEYS:
            if lookup in shorthands:
                return license
            continue
        if lookup in normalized_text:
            if license == "public-domain":
                try:
                    if "worksnotinthepublicdomain" in normalized_text:
                        return None
                except:
                    # some kind of unicode exception
                    return None
            return license
    return None



def get_useful_links(page):
    links = []

    tree = get_tree(page)
    if tree is None:
        return []

    # remove related content sections

    bad_section_finders = [
        # references and related content sections

        "//div[@class=\'relatedItem\']",  #http://www.tandfonline.com/doi/abs/10.4161/auto.19496
        "//ol[@class=\'links-for-figure\']",  #http://www.tandfonline.com/doi/abs/10.4161/auto.19496
        "//div[@class=\'citedBySection\']",  #10.3171/jns.1966.25.4.0458
        "//div[@class=\'references\']",  #https://www.emeraldinsight.com/doi/full/10.1108/IJCCSM-04-2017-0089
        "//div[@class=\'moduletable\']",  # http://vestnik.mrsu.ru/index.php/en/articles2-en/80-19-1/671-10-15507-0236-2910-029-201901-1
        "//div[contains(@class, 'ref-list')]", #https://www.jpmph.org/journal/view.php?doi=10.3961/jpmph.16.069
        "//div[contains(@class, 'references')]", #https://venue.ep.liu.se/article/view/1498
        "//div[@id=\'supplementary-material\']", #https://www.jpmph.org/journal/view.php?doi=10.3961/jpmph.16.069
        "//div[@id=\'toc\']",  # https://www.elgaronline.com/view/edcoll/9781781004326/9781781004326.xml
        "//div[contains(@class, 'cta-guide-authors')]",  # https://www.journals.elsevier.com/physics-of-the-dark-universe/
        "//div[contains(@class, 'footer-publication')]",  # https://www.journals.elsevier.com/physics-of-the-dark-universe/
        "//d-appendix",  # https://distill.pub/2017/aia/
        "//dt-appendix",  # https://distill.pub/2016/handwriting/
        "//div[starts-with(@id, 'dt-cite')]",  # https://distill.pub/2017/momentum/
        "//ol[contains(@class, 'ref-item')]",  # http://www.cjcrcn.org/article/html_9778.html
        "//div[contains(@class, 'NLM_back')]",      # https://pubs.acs.org/doi/10.1021/acs.est.7b05624
        "//div[contains(@class, 'NLM_citation')]",  # https://pubs.acs.org/doi/10.1021/acs.est.7b05624
        "//div[@id=\'relatedcontent\']",            # https://pubs.acs.org/doi/10.1021/acs.est.7b05624
        "//div[@id=\'author-infos\']",  # https://www.tandfonline.com/doi/full/10.1080/01639374.2019.1670767
        "//ul[@id=\'book-metrics\']",   # https://link.springer.com/book/10.1007%2F978-3-319-63811-9
        "//section[@id=\'article_references\']",   # https://www.nejm.org/doi/10.1056/NEJMms1702111
        "//section[@id=\'SupplementaryMaterial\']",   # https://link.springer.com/article/10.1057%2Fs41267-018-0191-3
        "//div[@id=\'attach_additional_files\']",   # https://digitalcommons.georgiasouthern.edu/ij-sotl/vol5/iss2/14/
        "//span[contains(@class, 'fa-lock')]",  # https://www.dora.lib4ri.ch/eawag/islandora/object/eawag%3A15303
        "//ul[@id=\'reflist\']",  # https://elibrary.steiner-verlag.de/article/10.25162/sprib-2019-0002
        "//div[@class=\'listbibl\']",  # http://sk.sagepub.com/reference/the-sage-handbook-of-television-studies
        "//div[contains(@class, 'summation-section')]",  # https://www.tandfonline.com/eprint/EHX2T4QAGTIYVPK7MJBF/full?target=10.1080/20507828.2019.1614768
        "//ul[contains(@class, 'references')]",  # https://www.tandfonline.com/eprint/EHX2T4QAGTIYVPK7MJBF/full?target=10.1080/20507828.2019.1614768
        "//p[text()='References']/following-sibling::p", # http://researcherslinks.com/current-issues/Effect-of-Different-Temperatures-on-Colony/20/1/2208/html
        "//span[contains(@class, 'ref-lnk')]",  # https://www.tandfonline.com/doi/full/10.1080/19386389.2017.1285143
        "//div[@id=\'referenceContainer\']",  # https://www.jbe-platform.com/content/journals/10.1075/ld.00050.kra
        "//div[contains(@class, 'table-of-content')]",  # https://onlinelibrary.wiley.com/doi/book/10.1002/9781118897126
        "//img[contains(@src, 'supplementary_material')]/following-sibling::p", # https://pure.mpg.de/pubman/faces/ViewItemOverviewPage.jsp?itemId=item_2171702
        "//span[text()[contains(., 'Supplemental Material')]]/parent::td/parent::tr",  # https://authors.library.caltech.edu/56142/
        "//div[@id=\'utpPrimaryNav\']",  # https://utpjournals.press/doi/10.3138/jsp.51.4.10
        "//p[@class=\'bibentry\']",  # http://research.ucc.ie/scenario/2019/01/Voelker/12/de
        "//a[contains(@class, 'cover-out')]",  # https://doi.org/10.5152/dir.2019.18142
        "//div[@class=\'footnotes\']",  # https://mhealth.jmir.org/2020/4/e19359/
        "//div[contains(@class, 'foot_notes')]",  # https://books.openedition.org/pupo/43808 — footnotes cite third-party PDFs (oxjob #786)
        "//*[contains(@class, 'widget--buy')]",  # https://books.openedition.org/pupo/43808 — "ePub / PDF" buy button → 7switch store (oxjob #786)
        # reference / footnote containers that cite third-party PDFs (oxjob #786, same bug as OpenEdition on other templates)
        "//div[contains(@class, 'eletters-comment')]",  # https://www.science.org/doi/10.1126/science.add2734 — reader eLetters cite third-party PDFs
        "//ol[contains(@class, 'articlereference')]",  # https://www.annualreviews.org/content/journals/10.1146/annurev-polisci-040723-013245
        "//li[contains(@class, 'refbody')]",  # annualreviews.org reference bodies
        "//ol[contains(@class, 'references')]",  # https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0316527 — WHO/UNAIDS reports cited in <ol class="references">
        "//section[@id=\'footnotes\']",  # https://dl.acm.org/doi/10.1145/3746132 — <section id="footnotes"> cites the UN report
        "//*[@role=\'doc-footnote\']",  # DPUB-ARIA footnote (dl.acm.org)
        "//*[@role=\'doc-endnotes\']",  # DPUB-ARIA endnotes
        "//*[@role=\'doc-bibliography\']",  # DPUB-ARIA bibliography (dl.acm.org <section id="bibliography">)
        "//h2[text()='References']/following-sibling::ul",  # http://hdl.handle.net/2027/spo.17063888.0037.114
        "//section[@id=\'article-references\']",  # https://journals.lww.com/academicmedicine/Fulltext/2015/05000/Implicit_Bias_Against_Sexual_Minorities_in.8.aspx
        "//div[@class=\'refs\']",  # https://articles.math.cas.cz/10.21136/AM.2020.0344-19
        "//div[@class=\'citation-content\']",  # https://cdnsciencepub.com/doi/10.1139/cjz-2019-0247
        "//li[@class=\'refbiblio\']",  # https://www.erudit.org/fr/revues/documentation/2021-v67-n1-documentation05867/1075634ar/
        "//div[@class=\'Citation\']", # https://mijn.bsl.nl/seksualiteit-kinderwens-vruchtbaarheidsproblemen-en-vruchtbaarhe/16090564
        "//section[@id=\'ej-article-sam-container\']", # https://journals.lww.com/epidem/Fulltext/2014/09000/Elemental_Composition_of_Particulate_Matter_and.5.aspx
        "//h4[text()='References']/following-sibling::p",  # https://editions.lib.umn.edu/openrivers/article/mapping-potawatomi-presences/
        "//li[contains(@class, 'article-references')]",  # https://www.nejm.org/doi/10.1056/NEJMc2032052
        "//section[@id=\'supplementary-materials']", # https://www.science.org/doi/pdf/10.1126/science.aan5893
        "//td[text()='References']/following-sibling::td", # http://www.rudmet.ru/journal/2021/article/33922/?language=en
        "//article[@id=\'ej-article-view\']//div[contains(@class, 'ejp-fulltext-content')]//p[contains(@id, 'JCL-P')]",  # https://journals.lww.com/oncology-times/Fulltext/2020/11200/UpToDate.4.aspx
        "//span[contains(@class, 'ref-list')]//span[contains(@class, 'reference')]", #  https://www.degruyter.com/document/doi/10.1515/ijamh-2020-0111/html
        "//div[contains(@class, 'ncbiinpagenav')]",  # https://www.ncbi.nlm.nih.gov/pmc/articles/PMC6657953/
        "//h4[text()[contains(., 'Multimedia Appendix')]]/following-sibling::a",  # https://www.researchprotocols.org/2019/1/e11540/
        "//section[contains(@class, 'references')]",  # http://ojs.ual.es/ojs/index.php/eea/article/view/5974
        "//h3[text()='Acknowledgements']/following-sibling::p",  # https://www.tandfonline.com/doi/full/10.1080/02635143.2016.1248928
        "//div[@id=\'references-list\']",  # https://www.cambridge.org/core/books/abs/juries-lay-judges-and-mixed-courts/worldwide-perspective-on-lay-participation/E0CA7057A55D03C4500371752E352571
        "//h2[text()='Notes']/following-sibling::ol//p[@class=\'alinea\']", # https://www.erudit.org/fr/revues/im/2015-n26-im02640/1037312ar/
        "//h2[text()='Policies and information']/following-sibling::ul",  # https://www.emerald.com/insight/content/doi/10.1108/RSR-06-2021-0025/full/html

        # can't tell what chapter/section goes with what doi
        "//div[@id=\'booktoc\']",  # https://link.springer.com/book/10.1007%2F978-3-319-63811-9
        "//div[@id=\'tocWrapper\']",  # https://www.elgaronline.com/view/edcoll/9781786431417/9781786431417.xml
        "//tr[@class=\'bookTocEntryRow\']",  # https://www.degruyter.com/document/doi/10.3138/9781487514976/html
        "//ul[@class=\'reference\']",
        "//li[@class=\'ref_layer\']",
    ]

    for section_finder in bad_section_finders:
        for bad_section in tree.xpath(section_finder):
            bad_section.clear(keep_tail=True)

    # now get the links
    link_elements = tree.xpath("//a")

    for link in link_elements:
        # NFC: a page may spell accents decomposed (e + U+0301, PhareSST's "Te&#769;le&#769;charger"), which never
        # equals the precomposed literals the anchor checks use ("télécharger"); oxjob #937
        link_text = unicodedata.normalize('NFC', link.text_content()).strip().lower()
        if link_text:
            link.anchor = link_text
            if "href" in link.attrib:
                link.href = link.attrib["href"]
        elif "data-tooltip" in link.attrib and 'download pdf' in link.attrib['data-tooltip'].lower():
            link.anchor = link.attrib['data-tooltip']
            if 'href' in link.attrib:
                link.href = link.attrib['href']
        elif 'title' in link.attrib and ('download fulltext' in link.attrib['title'].lower() or 'download pdf' in link.attrib['title'].lower()):
            link.anchor = 'title: {}'.format(link.attrib['title'])
            if 'href' in link.attrib:
                link.href = link.attrib['href']
        elif 'href' in link.attrib and '?create_pdf_query' in link.attrib['href'].lower():
            link.anchor = 'pdf_generator'
            link.href = link.attrib['href']
        else:
            # also a useful link if it has a solo image or icon in it whose src/alt/class includes "pdf"
            link_content_elements = [l for l in link]
            if len(link_content_elements) == 1:
                link_insides = link_content_elements[0]
                if link_insides.tag == "img":
                    img_src = link_insides.attrib.get("src", "")
                    img_alt = link_insides.attrib.get("alt", "")
                    if "pdf" in img_src.lower() or "pdf" in img_alt.lower():
                        link.anchor = "image: {}".format(img_src or img_alt)
                        if "href" in link.attrib:
                            link.href = link.attrib["href"]
                elif link_insides.tag in ("i", "span"):
                    icon_cls = link_insides.attrib.get("class", "")
                    if "pdf" in icon_cls.lower():
                        link.anchor = "icon: {}".format(icon_cls)
                        if "href" in link.attrib:
                            link.href = link.attrib["href"]

        if hasattr(link, "anchor") and hasattr(link, "href"):
            links.append(link)

    # parent classes are used to find the pdf download links
    for link in tree.xpath("//a"):
        parent_classes = ' '.join(link.xpath("./parent::*[1]/@class")).lower()
        if "pdf-download" in parent_classes or "pdf-container" in parent_classes:
            links.append(DuckLink(href=link.attrib.get("href"), anchor=link.text_content()))

    links += get_pdf_links_from_buttons(page)

    return links


def is_purchase_link(link):
    # = closed journal http://www.sciencedirect.com/science/article/pii/S0147651300920050
    if "purchase" in link.anchor:
        return True
    return False


# A link to an image, archive, data or media file is never the PDF (#2239 round 6: J-STAGE preview thumbnails, Zenodo
# figures, InvenioRDM's zip of every file); checked on the path, so "figure.png?download=1" counts.
NOT_PDF_FILE = re.compile(r"\.(?:jpe?g|png|gif|tiff?|bmp|svg|webp|zip|gz|tgz|tar|rar|7z|csv|tsv|xlsx?|mp4|mov|avi|mp3|"
                          r"wav|json|torrent|epub|mobi)$", re.I)


def is_not_pdf_file(url):
    try:
        parsed = urlparse(url or "")
    except ValueError:
        return False
    # archive.org's "ZIP of all files" link has no extension (http://archive.org/compress/02168_202012)
    if bool(NOT_PDF_FILE.search(parsed.path)):
        return True
    if parsed.netloc.endswith("archive.org") and parsed.path.startswith("/compress/"):
        return True
    if "/files/" in parsed.path.lower() and re.search(r"\.(?:docx?|pptx?|odt|rtf)$", parsed.path, re.I):
        return True
    return False


def has_bad_href_word(href):
    if is_not_pdf_file(href):  # skip to the next candidate link, not to no PDF at all
        return True
    href_blacklist = [
        # Citation exports, search results, preview-only downloads, and HTML redirectors
        "export-endnote",
        "export-ris",
        "export-bibtex",
        "searchresults.aspx",
        "metadatasearch",
        "/papers_preview/",
        "stacks.iop.org",

        # = closed 10.1021/acs.jafc.6b02480
        # editorial and advisory board
        "/eab/",

        # = closed 10.1021/acs.jafc.6b02480
        "/suppl_file/",

        # https://lirias.kuleuven.be/handle/123456789/372010
        "supplementary+file",

        # http://www.jstor.org/action/showSubscriptions
        "showsubscriptions",

        # 10.7763/ijiet.2014.v4.396
        "/faq",

        # 10.1515/fabl.1988.29.1.21
        "{{",

        # 10.2174/1389450116666150126111055
        "cdt-flyer",

        # 10.1111/fpa.12048
        "figures",

        # https://www.crossref.org/iPage?doi=10.3138%2Fecf.22.1.1
        "price-lists",

        # https://aaltodoc.aalto.fi/handle/123456789/30772
        "aaltodoc_pdf_a.pdf",

        # prescribing information, see http://www.nejm.org/doi/ref/10.1056/NEJMoa1509388#t=references
        "janssenmd.com",

        # prescribing information, see http://www.nejm.org/doi/ref/10.1056/NEJMoa1509388#t=references
        "community-register",

        # prescribing information, see http://www.nejm.org/doi/ref/10.1056/NEJMoa1509388#t=references
        "quickreference",

        # 10.4158/ep.14.4.458
        "libraryrequestform",

        # http://www.nature.com/nutd/journal/v6/n7/full/nutd201620a.html
        "iporeport",

        #https://ora.ox.ac.uk/objects/uuid:06829078-f55c-4b8e-8a34-f60489041e2a
        "no_local_copy",

        ".zip",

        # InvenioRDM's "Download all" button: a zip of every file in the record (https://zenodo.org/records/5807860)
        "/files-archive",

        # https://zenodo.org/record/1238858
        ".gz",

        # https://zenodo.org/record/1238858
        ".tar.",

        # GraphPad Prism data file, not a PDF
        ".pzfx",

        # http://www.bioone.org/doi/full/10.1642/AUK-18-8.1
        "/doi/full/10.1642",

        # dating site :(  10.1137/S0036142902418680 http://citeseerx.ist.psu.edu/viewdoc/summary?doi=10.1.1.144.7627
        "hyke.org",

        # is a citation http://orbit.dtu.dk/en/publications/autonomous-multisensor-microsystem-for-measurement-of-ocean-water-salinity(1dea807b-c309-40fd-a623-b6c28999f74f).html
        "&rendering=",

        ".fmatter",

        "/samples/",

        # http://ira.lib.polyu.edu.hk/handle/10397/78907
        "letter_to_publisher",

        # https://www.sciencedirect.com/science/article/abs/pii/S1428226796700911?via%3Dihub
        'first-page',

        # https://www.mitpressjournals.org/doi/abs/10.1162/evco_a_00219
        'lib_rec_form',

        # http://www.eurekaselect.com/107875/chapter/climate-change-and-snow-cover-in-the-european-alp
        'ebook-flyer',

        # http://digital.csic.es/handle/10261/134122
        'accesoRestringido',

        # https://www.springer.com/statistics/journal/11222
        '/productFlyer/',

        # https://touroscholar.touro.edu/nymc_fac_pubs/622/
        '/author_agreement',

        # http://orca.cf.ac.uk/115888/
        'supinfo.pdf',

        # http://orca.cf.ac.uk/619/
        '/Appendix',

        # https://digitalcommons.fairfield.edu/business-facultypubs/31/
        'content_policy.pdf',

        # http://cds.cern.ch/record/1338672
        'BookTOC.pdf',
        'BookBackMatter.pdf',

        # https://www.goodfellowpublishers.com/academic-publishing.php?content=doi&doi=10.23912/9781911396512-3599
        'publishers-catalogue',

        # https://orbi.uliege.be/handle/2268/212705
        "_toc_",

        # https://pubs.usgs.gov/of/2004/1004/
        "adobe.com/products/acrobat",

        # https://physics.aps.org/articles/v13/31
        "featured-article-pdf",

        # http://www.jstor.org.libezproxy.open.ac.uk/stable/1446650
        "modern-slavery-act-statement.pdf",

        # https://pearl.plymouth.ac.uk/handle/10026.1/15597
        "Deposit_Agreement",

        # https://www.e-elgar.com/shop/gbp/the-elgar-companion-to-social-economics-second-edition-9781783478538.html
        '/product_flyer/',

        # https://journals.lww.com/jbjsjournal/FullText/2020/05200/Better_Late_Than_Never,_but_Is_Early_Best__.15.aspx
        'links.lww.com/JBJS/F791',

        # https://ctr.utpjournals.press/doi/10.3138/ctr.171.005
        'ctr_media_kit',
        'ctr_advertising_rates',

        # https://www.taylorfrancis.com/books/9780429465307
        'format=googlePreviewPdf',
        'type=googlepdf',

        # https://doaj.org/article/09fd431c6c99432490d9c4dfbfb2be98
        'guide_authors',

        # http://cds.cern.ch/record/898845/files/
        '_TOC.pdf',
        '_BookBackMatter.pdf',
        '_BookTOC.pdf',

        # https://www.econometricsociety.org/publications/econometrica/2019/05/01/distributional-framework-matched-employer-employee-data
        '-supplement.pdf',

        # https://www.thebhs.org/publications/the-herpetological-journal/volume-29-number-3-july-2019/1935-06-observations-of-threatened-asian-box-turtles-i-cuora-i-spp-on-trade-in-vietnam
        'ethicspolicy.pdf',

        # https://journals.lww.com/annalsofsurgery/Abstract/9000/Frailty_in_Older_Patients_Undergoing_Emergency.95070.aspx
        'coi_disclosure.pdf',
        'open-practices-disclosure-form',

        # https://doi.org/10.1504/ijbge.2020.10028180
        '_leaflet.pdf',

        # https://search.mandumah.com/Record/1037229
        'User-manual.pdf',

        # https://dspace.stir.ac.uk/handle/1893/27593
        'table_final.pdf',

        # https://www.jmcp.org/doi/full/10.18553/jmcp.2019.25.7.817
        '/doi/full/10.18553/jmcp.',

        # http://repository.bilkent.edu.tr/handle/11693/75891
        'Bilkent-research-paper.pdf',

        # http://repositorio.conicyt.cl/handle/10533/172208
        'guia_busquedas_avanzadas.pdf',

        # https://journals.physiology.org/doi/abs/10.1152/ajplegacy.1910.26.6.413
        'PDFs/2017-Legacy-1516816496183.pdf',

        # https://opendocs.ids.ac.uk/opendocs/handle/20.500.12413/14067
        'TermsOfUse.pdf',

        # https://www.techscience.com/cmc/v70n3/44999
        'javascript:void',

        # https://www.nowpublishers.com/article/Details/FIN-015
        '/DownloadSummary/',

        # https://repositorio.unesp.br/handle/11449/161850
        'WOS000382116900027.pdf',

        # Site policies, login/access forms, non-PDF formats, catalogues, samples, and metadata exports
        'trademark-policy',
        '/login.html',
        '/library_access',
        '/request-a-copy',
        '?format=textfile',
        'fulljournal.kci',
        '/docucenter',
        '/topdownloads.html',
        '/latest-catalogues',
        '/download-the-app',
        'guidelines%20for%20author',
        'guidelines-for-author',
        'pdf-faq',
        'export-zotero',
        'frontespizio.pdf',
        '-amostra-',
        '/embreve',
        '/account/downloads',
        'facultyopinions.com/fulltext/doi/',
        '/fulltext/doi/',
        'pdf=chapter%20toc',
        'deposez-vos-pdf',
    ]

    href_whitelist = [
        # https://zenodo.org/record/3831263
        '190317_MainText_Figures_JNNP.pdf',
        # https://archive.nyu.edu/handle/2451/34777?mode=full
        'Using%20Google%20Forms%20to%20Track%20Library%20Space%20Usage%20w%20figures.pdf',
    ]
    href_whitelist_patterns = [
        # Wiley book front-matter landing pages expose the article PDF via
        # citation_pdf_url and /doi/pdf/10.1002/...fmatter anchors. The global
        # ".fmatter" blacklist is meant to avoid unrelated book front matter,
        # not to suppress a DOI-scoped Wiley PDF for the current row.
        r'(?:^|onlinelibrary\.wiley\.com)/doi/(?:pdfdirect|pdf|epdf)/10\.1002/[^?#\s"\'<>]+\.fmatter(?:[?#].*)?$',
        # TaylorFrancis book pages expose DOI-scoped PDF downloads through the
        # api.taylorfrancis.com content endpoint. The global "type=googlepdf"
        # blacklist suppresses catalog previews; keep the real DOI download.
        r'^https?://api\.taylorfrancis\.com/content/books/[^?#]+/download\?'
        r'(?=[^#]*\bidentifierName=doi\b)'
        r'(?=[^#]*\bidentifierValue=10\.)'
        r'(?=[^#]*\btype=googlepdf\b).*$',
    ]

    for good_word in href_whitelist:
        if good_word.lower() in href.lower():
            return False

    for good_pattern in href_whitelist_patterns:
        if re.search(good_pattern, href, re.IGNORECASE):
            return False

    for bad_word in href_blacklist:
        if bad_word.lower() in href.lower():
            return True

    bad_patterns = [
        r'jmir_v[a-z0-9]+_app\d+\.pdf',  # https://www.jmir.org/2019/9/e15011
        # A usage-statistics route shows how often the file was downloaded; it is not the file (#2239):
        # https://repository.hkust.edu.hk/ir/usage-metrics/download/1783.1-136951, anchor "Full-text downloads".
        # Only a path part named so: a file called "...non-linear metrics contribution.pdf" is still a file.
        r'/(?:usage|downloads?)[-_]?(?:metrics|statistics|stats)(?:[/?#]|$)',
        # A National Academies study's project page lists "Download all bios" (the committee members' biographies,
        # an 8-page dompdf file) before the report's own "Download PDF"; 160 NAP reports served the bios file as
        # their PDF (oxjob #1152, ZD 28305, 10.17226/28582 via projects/HMD-FNB-23-06/publication/28582).
        r'nationalacademies\.org/projects/[^/?#]+/download-bios(?:[/?#]|$)',
        # Project MUSE article summary pages are HTML abstracts, not PDFs
        r'muse\.jhu\.edu/article/\d+/summary(?:[/?#]|$)',
    ]

    for bad_pattern in bad_patterns:
        if re.findall(bad_pattern, href, re.IGNORECASE):
            return True

    return False


def has_bad_anchor_word(anchor_text):
    anchor_blacklist = [
        # = closed repo https://works.bepress.com/ethan_white/27/
        "user",
        "guide",

        # = closed 10.1038/ncb3399
        "checklist",

        # wrong link
        "abstracts",

        # http://orbit.dtu.dk/en/publications/autonomous-multisensor-microsystem-for-measurement-of-ocean-water-salinity(1dea807b-c309-40fd-a623-b6c28999f74f).html
        "downloaded publications",

        # https://hal.archives-ouvertes.fr/hal-00085700
        "metadata from the pdf file",
        "récupérer les métadonnées à partir d'un fichier pdf",

        # = closed http://europepmc.org/abstract/med/18998885
        "bulk downloads",

        # Whole-book PDF link on a book chapter page is not the chapter's own PDF
        "download book pdf",

        # http://www.utpjournals.press/doi/pdf/10.3138/utq.35.1.47
        "license agreement",

        # = closed 10.1021/acs.jafc.6b02480
        "masthead",

        # closed http://eprints.soton.ac.uk/342694/
        "download statistics",

        # no examples for these yet
        "supplement",
        "figure",
        "faq",

        # https://www.biodiversitylibrary.org/bibliography/829
        "download MODS",
        "BibTeX citations",
        "RIS citations",

        'ACS ActiveView PDF',

        # https://doi.org/10.11607/jomi.4336
        'Submission Form',

        # https://doi.org/10.1117/3.651915
        'Sample Pages',

        # https://babel.hathitrust.org/cgi/pt?id=uc1.e0000431916&view=1up&seq=24
        'Download this page',
        'Download left page',
        'Download right page',

        # https://touroscholar.touro.edu/nymc_fac_pubs/622/
        'author agreement',

        # https://www.longwoods.com/content/25849
        'map to our office',

        # https://www.e-elgar.com/shop/the-art-of-mooting
        'download flyer',

        # https://www.nowpublishers.com/article/Details/ENT-062
        'download extract',

        # https://utpjournals.press/doi/full/10.3138/jsp.48.3.137
        'Call for Papers',

        # https://brill.com/view/title/14711
        'View PDF Flyer',

        # https://doi.org/10.17582/journal.pjz/20190204150214
        'Full Text HTML',

        # https://openresearch-repository.anu.edu.au/password-login
        'Submitting an item to the Open Research repository',

        # https://www.wageningenacademic.com/doi/10.3920/BM2020.0057
        'Download our catalogue',

        # https://onlinelibrary.wiley.com/toc/15213994/1877/89/22
        'Reprint Order Form',
        'Cost Confirmation and Order Form',

        # Site apps, catalogues, stats, samples, metadata exports, and non-PDF formats
        'download the app',
        'top 10 downloads',
        'latest journals catalogue',
        'amostra do livro',
        'zotero',
        'frequently asked questions',
        'filter, browse and download',
        'full text xml',
        'download dataset as tab-delimited text',
    ]
    for bad_word in anchor_blacklist:
        if bad_word.lower() in anchor_text.lower():
            return True

    return False


def is_known_bad_link(resolved_url, link: DuckLink):
    if re.search(r'^https?://repositorio\.uchile\.cl/handle', resolved_url):
        # these are abstracts
        return re.search(r'item_\d+\.pdf', link.href or '')

    if re.search(r'^https?://dial\.uclouvain\.be', resolved_url):
        # disclaimer parameter is an unstable key
        return re.search(r'downloader\.php\?.*disclaimer=', link.href or '')

    if re.search(r'^https?://(?:www)?\.goodfellowpublishers\.com', resolved_url):
        return re.search(r'free_files/', link.href or '', re.IGNORECASE)

    if re.search(r'^https?://(?:www)?\.intellectbooks\.com', resolved_url):
        return re.search(r'_nfc', link.href or '', re.IGNORECASE)

    if re.search(r'^https?://philpapers.org/rec/FISBAI', resolved_url):
        return link.href and link.href.endswith('FISBAI.pdf')

    if re.search(r'^https?://eresearch\.qmu\.ac\.uk/', resolved_url):
        return link.href and 'appendix.pdf' in link.href

    bad_meta_pdf_links = [
        r'^https?://cora\.ucc\.ie/bitstream/',
        # https://cora.ucc.ie/handle/10468/3838
        r'^https?://zefq-journal\.com/',
        # https://zefq-journal.com/article/S1865-9217(09)00200-1/pdf
        r'^https?://www\.nowpublishers\.com/',
        # https://www.nowpublishers.com/article/Details/ENT-062
        r'^https://dsa\.fullsight\.org/api/v1/'
    ]

    if link.anchor == '<meta citation_pdf_url>':
        for url_pattern in bad_meta_pdf_links:
            if re.search(url_pattern, link.href or ''):
                return True

    bad_meta_pdf_sites = [
        # https://researchonline.federation.edu.au/vital/access/manager/Repository/vital:11142
        r'^https?://researchonline\.federation\.edu\.au/vital/access/manager/Repository/',
        r'^https?://www.dora.lib4ri.ch/[^/]*/islandora/object/',
        r'^https?://ifs\.org\.uk/publications/',
        # https://ifs.org.uk/publications/14795
        r'^https?://ogma\.newcastle\.edu\.au',
        # https://nova.newcastle.edu.au/vital/access/manager/Repository/uon:6800/ATTACHMENT01
        r'^https?://cjon\.ons\.org',
        # https://cjon.ons.org/file/laursenaugust2020cjonpdf/download
        r'^https?://nowpublishers\.com',
        # https://nowpublishers.com/article/Details/ENT-085-2
        r'^https?://dspace\.library\.uu\.nl',
        # a better link with no redirect is in the page body
    ]

    if link.anchor == '<meta citation_pdf_url>':
        for url_pattern in bad_meta_pdf_sites:
            if re.search(url_pattern, resolved_url or ''):
                return True

    if link.href == 'https://dsq-sds.org/article/download/298/345':
        return True

    return False

def get_pdf_from_javascript(page):
    patterns = [
        r'"pdfUrl":"(.*?)"',
        r'"exportPdfDownloadUrl": ?"(.*?)"',
        r'"downloadPdfUrl":"(.*?)"',
        r'"fullTextPdfUrl":"(.*?)"'
    ]
    matches = []
    for pattern in patterns:
        matches += re.findall(pattern, page)
    if matches:
        return DuckLink(href=decode_escaped_href(matches[0]), anchor="JavaScript PDF")
    return None


def find_sciencedirect_pdf_link(resolved_url, soup, page_with_scripts=None):
    """
    Find PDF link specifically for ScienceDirect pages
    """
    if "sciencedirect.com" not in resolved_url:
        return None

    # First check for the ViewPDF link in the accessbar
    pdf_links = soup.select('.ViewPDF a')
    if pdf_links:
        href = pdf_links[0].get('href')
        # If href is directly available
        if href and href.startswith('http'):
            return DuckLink(href=href, anchor="View PDF")

    # If no direct link, construct the PDF URL from page metadata
    page_str = str(soup)

    # Extract the pii value (article identifier)
    pii_match = re.search(r'<meta\s+content="([^"]+)"\s+name="citation_pii"', page_str)
    if not pii_match:
        pii_match = re.search(r'"pii":"([^"]+)"', page_str)

    if pii_match:
        pii = pii_match.group(1)

        # For ScienceDirect, we can construct the PDF URL with a standard pattern
        # The format is typically:
        # https://www.sciencedirect.com/science/article/pii/{PII}/pdfft?md5={MD5_HASH}&pid={PID}

        # First, try to find these values in the page
        md5_match = re.search(r'"md5":"([^"]+)"', page_str)
        pid_match = re.search(r'"pid":"([^"]+)"', page_str)

        if md5_match and pid_match:
            md5 = md5_match.group(1)
            pid = pid_match.group(1)
            pdf_url = f"https://www.sciencedirect.com/science/article/pii/{pii}/pdfft?md5={md5}&pid={pid}"
            return DuckLink(href=pdf_url, anchor="ScienceDirect PDF")
        else:
            # If we can't find the md5 and pid, we can still construct a URL that will redirect
            # This may not work for all articles but is worth trying
            pdf_url = f"https://www.sciencedirect.com/science/article/pii/{pii}/pdf"
            return DuckLink(href=pdf_url, anchor="ScienceDirect PDF")

    # Look for PDF links with specific patterns in the URL
    pdf_url_pattern = re.search(
        r'(https://www\.sciencedirect\.com/science/article/pii/[A-Za-z0-9]+/pdf(?:ft)?(?:\?[^"\'&\s]+)?)', page_str)
    if pdf_url_pattern:
        return DuckLink(href=pdf_url_pattern.group(1), anchor="ScienceDirect PDF")

    return None


# sui generis Verlag (suigeneris-verlag.ch, DOIs 10.38107/NNN): every book page carries the whole catalogue, one
# div.book_content.content_slug_<NNN> block per book, each with its own "OA-PDF laden" link (a.download_oa). Only
# the page's div.detail_page_buecher data-book attribute names the page's own book; its og:url is the home page, so
# a doi.org address sniffs to that. The finder took the first PDF on the page, the newest book's (oa_pdf-080 for
# every book), and stored parses held another book's PDF (056, 060, 067 -> 078; 015 -> 025; 041 -> 071). A book page
# gives only its own book's link, or none. Oxjob #937.
def is_suigeneris_page(resolved_url, soup):
    og_url = soup.find('meta', attrs={'property': 'og:url'})
    hosts = [urlparse(resolved_url or '').hostname or '',
             urlparse(og_url.get('content', '') if og_url else '').hostname or '']
    return any(h.lower().endswith('suigeneris-verlag.ch') for h in hosts)


def find_suigeneris_book_pdf_link(resolved_url, soup):
    """(True, the page's own book's OA-PDF link or None) for a sui generis book page; (False, None) otherwise."""
    page = soup.find('div', class_='detail_page_buecher', attrs={'data-book': True})
    if page is None or not is_suigeneris_page(resolved_url, soup):
        return False, None
    book = (page.get('data-book') or '').strip()
    block = soup.find('div', class_=f'content_slug_{book}') if book else None
    link = block.find('a', class_='download_oa', href=True) if block is not None else None
    if link is None or not link['href'].strip():
        return True, None
    return True, DuckLink(href=link['href'].strip(), anchor='OA-PDF')


def find_pdf_link(resolved_url, soup, page_with_scripts=None) -> DuckLink:
    from parseland_lib.publisher.parsers.utp import UniversityOfTorontoPress
    # before looking in links, look in meta for the pdf link
    # = open journal http://onlinelibrary.wiley.com/doi/10.1111/j.1461-0248.2011.01645.x/abstract
    # = open journal http://doi.org/10.1002/meet.2011.14504801327
    # = open repo http://hdl.handle.net/10088/17542
    # = open http://handle.unsw.edu.au/1959.4/unsworks_38708 cc-by

    # logger.info(page)
    page = str(soup)

    if "sciencedirect.com" in resolved_url:
        sd_link = find_sciencedirect_pdf_link(resolved_url, soup, page_with_scripts)
        if sd_link:
            return sd_link

    is_sg_book_page, sg_link = find_suigeneris_book_pdf_link(resolved_url, soup)
    if is_sg_book_page:
        return sg_link

    links = [get_pdf_in_meta(page)] + [get_pdf_from_javascript(page_with_scripts or page)] + get_useful_links(page)
    links = [link for link in links if link is not None]

    # Prioritize PDF-shaped candidates before applying the 50-link safety cap.
    # On busy publisher pages (e.g. www.jacc.org, www.auajournals.org), the
    # actual PDF anchor sits past 50+ navigation / sidebar / related-articles
    # links — the unsorted cap was silently clipping them. Sorting PDF-shaped
    # links to the front keeps the 50-cap as a hard upper bound while ensuring
    # every plausible PDF link is evaluated.
    _META_PDF_TOKENS = (
        "format=pdf",
        "/article/download/",
        "downloadarticlefile",
        "journal-article-file",
        "getfile.php",
        "/storage/download/",
    )

    _PDF_BUTTON_ANCHORS = frozenset((
        "pdf", "download pdf", "article pdf", "full text pdf", "view pdf", "get pdf", "open pdf", "pdf/epub",
    ))

    def _is_url_pdf_shaped(l) -> bool:
        h = (l.href or "").strip().lower()
        if not h or h in ("/", ".", "./") or h.startswith("#"):
            return False
        if any(t in h for t in ("/pdf", "/epdf", "pdfft", ".pdf", "downloadpdf", "/deliver?redirecturl=/content/")):
            return True
        if l.anchor == "<meta citation_pdf_url>" and any(t in h for t in _META_PDF_TOKENS):
            return True
        return False

    def _is_anchor_pdf_shaped(l) -> bool:
        h = (l.href or "").strip().lower()
        if not h or h in ("/", ".", "./") or h.startswith("#") or h.endswith("/"):
            return False
        anc = " ".join((l.anchor or "").lower().split())
        return anc in _PDF_BUTTON_ANCHORS and not has_bad_href_word(h)

    url_pdf_shaped = [l for l in links if _is_url_pdf_shaped(l)]
    anchor_pdf_shaped = [l for l in links if not _is_url_pdf_shaped(l) and _is_anchor_pdf_shaped(l)]
    others = [l for l in links if not _is_url_pdf_shaped(l) and not _is_anchor_pdf_shaped(l)]
    links = (url_pdf_shaped + anchor_pdf_shaped + others)[:50]  # limit to 50 links

    for link in links:

        href_s = (link.href or "").strip()
        if not href_s or href_s in ("/", ".", "./") or href_s.startswith("#"):
            continue

        if is_known_bad_link(resolved_url, link):
            continue

        if is_purchase_link(link):
            continue

        # there are some links that are SURELY NOT the pdf for this article
        if has_bad_anchor_word(link.anchor):
            continue

        # there are some links that are SURELY NOT the pdf for this article
        if has_bad_href_word(link.href):
            continue

        # don't include links with newlines
        if link.href and "\n" in link.href and not any(s in link.href for s in [
            'securityanddefence.pl'
        ]):
            continue

        # A bare domain root URL (e.g. "http://www.dgim.de") or a non-meta DOI resolver link is never a PDF link.
        if href_s.startswith(('http://', 'https://')):
            _parsed_href = urlparse(href_s)
            if _parsed_href.path in ('', '/') and not _parsed_href.query:
                continue
            if link.anchor != "<meta citation_pdf_url>" and (_parsed_href.hostname or '').lower() in ('doi.org', 'dx.doi.org', 'www.doi.org'):
                continue

        # download link ANCHOR text is something like "manuscript.pdf" or like "PDF (1 MB)"
        # = open repo http://hdl.handle.net/1893/372
        # = open repo https://research-repository.st-andrews.ac.uk/handle/10023/7421
        # = open repo http://dro.dur.ac.uk/1241/
        if link.anchor and "pdf" in link.anchor.lower():
            # handle https://utpjournals.press/doi/full/10.3138/tjt-2021-0016
            if (
                UniversityOfTorontoPress(soup).is_publisher_specific_parser()
                and "epdf" in link.href
            ):
                continue
            else:
                return link

        # button says download
        # = open repo https://works.bepress.com/ethan_white/45/
        # = open repo http://ro.uow.edu.au/aiimpapers/269/
        # = open repo http://eprints.whiterose.ac.uk/77866/
        if "download" in link.anchor or "télécharger" in link.anchor:
            if "citation" in link.anchor:
                pass
            else:
                return link

        # DSpace 7 bitstream download links
        # = open repo https://openrepository.aut.ac.nz/items/3d5db77d-22ff-44b4-b460-6b5949e958a7
        if link.href and "/bitstreams/" in link.href and link.href.rstrip("/").endswith("/download"):
            return link

        # want it to match for this one https://doi.org/10.2298/SGS0603181L
        # but not this one: 10.1097/00003643-201406001-00238
        if (
            not soup.find('meta', {'name': lambda x: x and 'wkhealth' in x})
            and not UniversityOfTorontoPress(soup).is_publisher_specific_parser()
        ):
            if link.anchor and "full text" in link.anchor.lower():
                return link

            # "article text"
            if link.anchor and 'текст статьи' in link.anchor.lower():
                return link

        # https://www.oclc.org/research/publications/2020/resource-discovery-twenty-first-century-library.html
        if (
            re.search(r'^https?://(www\.)?oclc\.org', resolved_url)
            and link.href and link.href.endswith('.pdf')
            and link.anchor and ('download' in link.anchor.lower() or 'read' in link.anchor.lower())
        ):
            return link

        # https://www.aida-itea.org/index.php/revista-itea/contenidos?idArt=911&lang=esp
        if "aida-itea.org" in resolved_url and "pdf" in link.href:
            return link

        # http://www.rudmet.ru/journal/2021/article/33922/?language=en
        if (
            re.search(r'^https?://(www\.)?rudmet\.ru/journal/', resolved_url)
            and link.href and re.search(r'^https?://(www\.)?rudmet\.net/media/articles/.*\.pdf$', link.href)
        ):
            return link

        # https://dspace.library.uu.nl/handle/1874/354530
        # https://dspace.library.uu.nl/handle/1874/383562
        if (
            re.search(r'^https?://dspace\.library\.uu\.nl/', resolved_url)
            and link.anchor and  'open access version via utrecht university repository' in link.anchor.lower()
        ):
            return link


        # download link is identified with an image
        for img in link.findall(".//img"):
            try:
                if "pdf" in img.attrib["src"].lower() or "pdf" in img.attrib["class"].lower():
                    return link
            except KeyError:
                pass

        try:
            if "pdf" in link.attrib["title"].lower():
                return link
            if "download/pdf" in link.href:
                return link
        except KeyError:
            pass

        anchor = link.anchor or ''
        href = link.href or ''
        href_low = href.lower()
        anchor_low = anchor.lower().strip()
        version_labels = ['submitted version', 'accepted version', 'published version', 'accepted manuscript']

        if (
            any(re.match(r'^{}(?:\s+\([0-9.,gmkb ]+\))?$'.format(label), anchor_low) for label in version_labels)
            and (href_low.endswith('.pdf') or '.pdf?' in href_low)
        ):
            return link

        # Direct .pdf links with standard full-text/open/download labels across repositories and international journals
        # (e.g. Italian IRIS "Visualizza/Apri", Russian "скачать", Chinese "全文阅读", "Main document", "Full Paper").
        if (href_low.endswith('.pdf') or '.pdf?' in href_low) and any(
            lbl in anchor_low for lbl in (
                'visualizza/apri', 'скачать', '全文阅读', 'main document',
                'read full article', 'full paper', 'show full text',
                'access the full journal article',
            )
        ):
            return link

        # UN-iLibrary / iLibrary chapter/book reader links (/deliver?redirecturl=/content/...)
        if '/deliver?redirecturl=/content/' in href_low and anchor_low == 'reader':
            return link

    return None


def get_link_target(url, base_url, strip_jsessionid=True):
    if strip_jsessionid:
        url = strip_jsessionid_from_url(url)
    if base_url:
        url = urljoin(base_url, url)
    return url


def clean_pdf_url(pdf_url, pdf_download_link):
    replacements = [
        (r'https?://recyt\.fecyt\.es/index\.php/EPI/article/view/', '/article/view/', '/article/download/'),
        (r'https?://(www\.)?(mitpressjournals\.org|journals\.uchicago\.edu)/doi/full/10\.+', '/doi/full/', '/doi/pdf/'),
        (r'https?://(www\.)?ascopubs\.org/doi/full/10\.+', '/doi/full/', '/doi/pdfdirect/'),
        (r'https?://(www\.)?(ahajournals\.org|journals\.sagepub\.com)/doi/reader/10\..+', '/doi/reader/', '/doi/pdf/'),
        (r'https?://(www\.)?tandfonline\.com/doi/full/10\..+', '/doi/full/', '/doi/pdf/'),
        (r'https?://(www\.)?tandfonline\.com/doi/abs/10\..+', '/doi/abs/', '/doi/pdf/'),
        (r'https?://(www\.)?(tandfonline\.com|ajronline\.org|pubs\.acs\.org|royalsocietypublishing\.org)/doi/epdf/10\..+', '/doi/epdf/', '/doi/pdf/'),
        (r'https?://(www\.)?onlinelibrary\.wiley\.com/doi/epdf/10\..+', '/epdf/', '/pdfdirect/'),
        (r'https?://(journals\.)?healio\.com/doi/epdf/10\..+', '/doi/epdf/', '/doi/pdf/'),
        (r'https?://(pubs\.)?rsna\.org/doi/epdf/10\..+', '/doi/epdf/', '/doi/pdf/')
    ]

    for pattern, old, new in replacements:
        if re.match(pattern, pdf_url):
            pdf_url = pdf_url.replace(old, new)
            pdf_download_link.href = pdf_download_link.href.replace(old, new)
            break

    return pdf_url, pdf_download_link


def discard_pdf_url(pdf_url, landing_url):

    parsed_pdf_url = urlparse(pdf_url)

    # PDF URLs work but aren't stable
    if parsed_pdf_url.hostname and parsed_pdf_url.hostname.endswith('exlibrisgroup.com') \
            and parsed_pdf_url.query and 'Expires=' in parsed_pdf_url.query:
        return True

    # many papers on the same page
    if landing_url == 'https://www.swarthmore.edu/donna-jo-napoli/publications-available-download':
        return True

    return False

def get_pdf_links_from_buttons(page):
    tree = get_tree(page)
    pdf_links = []
    if tree is not None:
        button_elements = tree.xpath("//button[@onclick]")
        for button in button_elements:
            onclick = button.attrib.get("onclick", "")
            match = re.search(r"(https?:\/\/[^\s'\"]+\.pdf)", onclick)
            if match:
                pdf_links.append(DuckLink(href=match.group(1), anchor="<button onclick>"))
    return pdf_links


def find_doc_download_link(page):
    for link in get_useful_links(page):
        # there are some links that are FOR SURE not the download for this article
        if has_bad_href_word(link.href):
            continue

        if has_bad_anchor_word(link.anchor):
            continue

        # = open repo https://lirias.kuleuven.be/handle/123456789/372010
        if ".doc" in link.href or ".doc" in link.anchor:
            return link

    return None


def find_bhl_view_link(url, page_content):
    hostname = urlparse(url).hostname
    if not (hostname and hostname.endswith('biodiversitylibrary.org')):
        return None

    view_links = [link for link in get_useful_links(page_content) if link.anchor == 'view article']
    return view_links[0] if view_links else None


def try_pdf_link_as_doc(resolved_url):
    hostname = urlparse(resolved_url).hostname
    if not hostname:
        return False

    doc_hosts = [
        'paleorxiv.org',
        'osf.io',
    ]

    for host in doc_hosts:
        if hostname.endswith(host):
            return True

    return False

def trust_repo_license(resolved_url):
    hostname = urlparse(resolved_url).hostname
    if not hostname:
        return False

    trusted_hosts = [
        'babel.hathitrust.org',
        'quod.lib.umich.edu',
        'taju.uniarts.fi',
    ]

    for host in trusted_hosts:
        if hostname.endswith(host):
            return True

    return False

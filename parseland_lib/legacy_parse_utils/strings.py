import re

import bs4
from bs4 import UnicodeDammit
from lxml import html, etree
from unidecode import unidecode



def clean_html(raw_html):
    cleanr = re.compile('<\w+.*?>')
    cleantext = re.sub(cleanr, '', raw_html)
    return cleantext

def _collect_cleanup_targets(soup):
    from parseland_lib.publisher.parsers.wiley import Wiley
    to_extract = []
    to_extract.extend(soup('script'))
    to_extract.extend(soup.find_all("div", {'class': 'table-of-content'}))
    to_extract.extend(soup.find_all("li", {'class': 'linked-article__item'}))

    if Wiley(soup).is_publisher_specific_parser():
        to_extract.extend(soup.find_all('div', {'class': 'hubpage-menu'}))

    try:
        for meta in soup.find_all('meta', {'property': 'og:site_name'}):
            if 'Oncology Nursing Society' in meta.get('content'):
                to_extract.extend(soup.find_all('div', {'class': 'view-issue-articles'}))
                break
    except Exception:
        pass
    return to_extract


def cleanup_soup(soup):
    from parseland_lib.fast_soup import IndexedSoup
    try:
        to_extract = _collect_cleanup_targets(soup)
        if to_extract:
            if type(soup) is IndexedSoup:
                soup._fast_extract_leaves(to_extract)
            else:
                for el in to_extract:
                    if el.parent is not None:
                        el.extract()
    except Exception:
        pass
    return soup


def cleanup_soup_with_snapshot(soup, need_before_str=True):
    """Extract cleanup targets from `soup` and return `(before_str, soup, after_str)`.
    When `need_before_str` is True on an HTML IndexedSoup with targets to remove,
    builds both `before_str` and `after_str` in a single DOM walk."""
    from parseland_lib.fast_soup import IndexedSoup, _fast_decode_html_pair

    if not need_before_str:
        cleanup_soup(soup)
        return '', soup, str(soup)

    if type(soup) is IndexedSoup and not soup.is_xml:
        try:
            to_extract = _collect_cleanup_targets(soup)
        except Exception:
            before_str = str(soup)
            return before_str, soup, before_str

        if not to_extract:
            before_str = str(soup)
            return before_str, soup, before_str

        # If before_str is already cached, just extract and serialize once after.
        if soup._str_cache is not None:
            before_str = soup._str_cache
            soup._fast_extract_leaves(to_extract)
            return before_str, soup, str(soup)

        skip_ids = {id(el) for el in to_extract if el.__dict__.get("parent") is not None}
        if not skip_ids:
            before_str = str(soup)
            return before_str, soup, before_str

        before_str, after_str = _fast_decode_html_pair(soup, skip_ids)
        if before_str is not None:
            soup._fast_extract_leaves(to_extract, new_str_cache=after_str)
            return before_str, soup, after_str

    before_str = str(soup)
    cleanup_soup(soup)
    return before_str, soup, str(soup)

def remove_punctuation(input_string):
    # from http://stackoverflow.com/questions/265960/best-way-to-strip-punctuation-from-a-string-in-python
    no_punc = input_string
    if input_string:
        no_punc = "".join(
            e for e in input_string if (e.isalnum() or e.isspace()))
    return no_punc

def normalize(text):
    if isinstance(text, bytes):
        text = str(text, 'ascii')
    response = text.lower()
    response = unidecode(response)
    response = clean_html(response)  # has to be before remove_punctuation
    response = remove_punctuation(response)
    response = re.sub(r"\b(a|an|the)\b", "", response)
    response = re.sub(r"\b(and)\b", "", response)
    response = re.sub(r"\s+", "", response)
    return response

def normalized_strings_equal(str1, str2):
    if str1 and str2:
        return normalize(str1) == normalize(str2)
    return False


def strip_jsessionid_from_url(url):
    url = re.sub(r";jsessionid=\w+", "", url)
    return url

def decode_escaped_href(href):
    if re.search(r'\\u[0-9a-fA-F]{4}', href):
        try:
            return href.encode().decode('unicode-escape')
        except UnicodeDecodeError:
            pass

    return href

_UTF8_HTML_PARSER = html.HTMLParser(encoding='utf-8')


def get_tree(page):
    if page is None:
        return None

    if isinstance(page, bs4.BeautifulSoup):
        page = str(page)
    elif not isinstance(page, str):
        # handle any other non-string types
        try:
            page = str(page)
        except UnicodeDecodeError:
            # Handle the case where page cannot be converted to string
            return None

    if "&nbsp;" in page:
        page = page.replace("&nbsp;", " ")  # otherwise starts-with for lxml doesn't work
    try:
        page_bytes = page.encode('utf-8')
        tree = html.fromstring(page_bytes, parser=_UTF8_HTML_PARSER)
    except (etree.XMLSyntaxError, etree.ParserError):
        tree = None
    return tree


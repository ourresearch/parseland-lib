from urllib.parse import urlparse

_ROUTER_HOSTS = frozenset({'doi.org', 'dx.doi.org', 'www.doi.org', 'hdl.handle.net', 'localhost', '127.0.0.1'})


def _is_usable_base(url):
    if not url:
        return False
    u = url.strip()
    if not u.startswith(('http://', 'https://')):
        return False
    host = (urlparse(u).hostname or '').lower()
    return bool(host) and host not in _ROUTER_HOSTS


def get_base_url_from_soup(soup):
    """Extract base URL from BeautifulSoup object."""
    base_tag = soup.find('base', href=True)
    if base_tag and _is_usable_base(base_tag['href']):
        return base_tag['href'].strip()

    canonical = soup.find('link', {'rel': 'canonical', 'href': True})
    if canonical and _is_usable_base(canonical['href']):
        return canonical['href'].strip()

    og_url = soup.find('meta', {'property': 'og:url', 'content': True})
    if og_url and _is_usable_base(og_url['content']):
        return og_url['content'].strip()

    meta_url_tags = [
        ('meta', {'name': 'citation_abstract_html_url', 'content': True}),
        ('meta', {'name': 'citation_fulltext_html_url', 'content': True}),
        ('meta', {'name': 'citation_public_url', 'content': True}),
        ('meta', {'name': 'citation_url', 'content': True}),
        ('meta', {'name': 'dc.identifier', 'content': True}),
        ('meta', {'property': 'al:web:url', 'content': True}),
    ]

    for tag, attrs in meta_url_tags:
        meta = soup.find(tag, attrs)
        if meta and _is_usable_base(meta['content']):
            return meta['content'].strip()

    for meta in soup.find_all('meta', content=True):
        content = meta['content'].strip()
        if _is_usable_base(content):
            parsed = urlparse(content)
            return f"{parsed.scheme}://{parsed.netloc}"

    # default
    return ""
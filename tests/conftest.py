"""
Pytest fixtures for Parseland parser tests.
"""
import gzip
import json
import os
import sys

import requests
import pytest
from functools import lru_cache
from typing import Optional

@pytest.fixture(autouse=True)
def _soup_index_checked(tmp_path, monkeypatch):
    """Every test's parse runs the soup index in check mode (oxjob #2849): each answer it gives is compared with
    BeautifulSoup's own, and a test fails on any difference."""
    from parseland_lib import soup_index
    log = tmp_path / "soup_index_check.log"
    monkeypatch.setattr(soup_index, "_VERIFY", True)
    monkeypatch.setenv("PARSELAND_SOUP_INDEX_VERIFY", str(log))
    yield
    assert not log.exists() or not log.read_text(), log.read_text()[:2000]


TAXICAB_BASE = "http://harvester-load-balancer-366186003.us-east-1.elb.amazonaws.com/taxicab"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _dev_bundle() -> Optional[str]:
    if os.environ.get("PARSELAND_GATE_DEV"):
        return os.environ["PARSELAND_GATE_DEV"]
    try:
        sys.path.insert(0, ROOT)
        from gate import corpus
        return corpus.bundle_dir("dev")
    except Exception:
        return None


@lru_cache(maxsize=1)
def _frozen_index():
    d = _dev_bundle()
    path = os.path.join(d, "regression", "index.json") if d else None
    return (d, json.load(open(path))) if path and os.path.exists(path) else (None, {})


def frozen_html_for_doi(doi: str) -> Optional[str]:
    """The page this DOI's test was frozen on (gate dev bundle, oxjob #1791), so tests never fetch live."""
    d, idx = _frozen_index()
    hit = idx.get(doi)
    if not hit or "file" not in hit:
        return None
    return gzip.open(os.path.join(d, "regression", hit["file"])).read().decode("utf-8", "replace")


@lru_cache(maxsize=500)
def fetch_html_for_doi(doi: str) -> Optional[str]:
    """
    HTML for a DOI: the frozen copy from the gate's dev bundle when present, else a live Taxicab fetch
    (which pytest --disable-socket, as in CI, turns into None, so the test skips).
    """
    # Remove https://doi.org/ prefix if present
    if doi.startswith("https://doi.org/"):
        doi = doi[16:]

    frozen = frozen_html_for_doi(doi)
    if frozen is not None:
        return frozen

    # Step 1: Get html_uuid from Taxicab
    taxicab_url = f"{TAXICAB_BASE}/doi/{doi}"
    try:
        response = requests.get(taxicab_url, timeout=30)
        if response.status_code != 200:
            return None
        data = response.json()

        # Get the download URL for HTML
        html_items = data.get("html", [])
        if not html_items:
            return None

        download_url = html_items[0].get("download_url")
        if not download_url:
            return None

        # Step 2: Fetch the actual HTML
        html_response = requests.get(download_url, timeout=30)
        if html_response.status_code != 200:
            return None

        return html_response.text
    except Exception as e:
        print(f"Error fetching HTML for {doi}: {e}")
        return None


@pytest.fixture
def get_html():
    """Fixture that returns the fetch_html_for_doi function."""
    return fetch_html_for_doi

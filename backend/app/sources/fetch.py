"""HTTP helpers for downloading public data files."""

import logging
import time

import httpx

logger = logging.getLogger(__name__)

HEADERS = {"User-Agent": "USDataPortal/1.0 (public data importer)"}
TIMEOUT = httpx.Timeout(60.0, read=600.0)
RETRIES = 3


def exists(url: str) -> bool:
    """True if the URL serves a file (probes with a 1-byte range request)."""
    try:
        r = httpx.get(url, headers={**HEADERS, "Range": "bytes=0-0"},
                      timeout=TIMEOUT, follow_redirects=True)
    except httpx.HTTPError:
        return False
    return r.status_code in (200, 206)


def _retryable(error: httpx.HTTPError) -> bool:
    """Network errors and 5xx responses are retried; 4xx (e.g. 404) aren't."""
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code >= 500
    return True


def get_bytes(url: str) -> bytes:
    """Download a whole file, retrying transient failures."""
    for attempt in range(1, RETRIES + 1):
        try:
            r = httpx.get(url, headers=HEADERS, timeout=TIMEOUT,
                          follow_redirects=True)
            r.raise_for_status()
            return r.content
        except httpx.HTTPError as e:
            if attempt == RETRIES or not _retryable(e):
                raise
            logger.warning("Download failed (%s), retrying: %s", e, url)
            time.sleep(5 * attempt)
    raise RuntimeError("unreachable")


def get_lines(url: str, keep=None) -> list:
    """
    Download a text file as a list of lines, streaming it so only kept lines
    are held in memory. If `keep` is given, only lines for which keep(line) is
    true are returned (the first line, usually a header, is always kept).
    """
    for attempt in range(1, RETRIES + 1):
        try:
            with httpx.stream("GET", url, headers=HEADERS, timeout=TIMEOUT,
                              follow_redirects=True) as r:
                r.raise_for_status()
                lines = []
                first = True
                for line in r.iter_lines():
                    if first or keep is None or keep(line):
                        lines.append(line)
                    first = False
                return lines
        except httpx.HTTPError as e:
            if attempt == RETRIES or not _retryable(e):
                raise
            logger.warning("Download failed (%s), retrying: %s", e, url)
            time.sleep(5 * attempt)
    raise RuntimeError("unreachable")

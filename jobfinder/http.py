"""Small HTTP helpers built on the standard library, so runs need no installs."""
from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request

USER_AGENT = "jobfinder/0.1 (+personal job search tool)"
TIMEOUT = 30


class FetchError(Exception):
    pass


def _request(url: str, data: bytes | None = None, headers: dict | None = None,
             method: str | None = None, retries: int = 3) -> bytes:
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    last: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            last = e
            # 404/400/403 will not get better with a retry
            if e.code in (400, 401, 403, 404, 410, 422):
                break
            wait = 3 * (attempt + 1) ** 2            # 3, 12, 27 seconds
            if e.code == 429:
                try:
                    wait = max(wait, min(60, int(e.headers.get("Retry-After", "0"))))
                except ValueError:
                    pass
            if attempt < retries:
                time.sleep(wait)
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as e:   # HTTPException: a reply cut off mid way
            last = e
            time.sleep(2 * (attempt + 1))
    raise FetchError(f"{method or ('POST' if data else 'GET')} {url}: {last}")


def get_json(url: str, headers: dict | None = None, retries: int = 3):
    return json.loads(_request(url, headers=headers, retries=retries))


def post_json(url: str, payload: dict, headers: dict | None = None, retries: int = 3):
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    return json.loads(_request(url, data=json.dumps(payload).encode(), headers=hdrs,
                               method="POST", retries=retries))

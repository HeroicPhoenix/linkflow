"""Probe local Nginx/API/MySQL with the configured Host, without public DNS or FRP."""

import argparse
import json
import os
import re
import sys
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

HTTP_TIMEOUT = 15


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def probe(ready=False):
    origin = urlsplit(os.environ.get("PUBLIC_BASE_URL", ""))
    if not origin.hostname or origin.scheme not in ("http", "https") or origin.username or origin.password:
        raise ValueError("PUBLIC_BASE_URL is invalid")
    path = "health" if ready else "live"
    request = Request(f"http://127.0.0.1:8080/api/v1/{path}", headers={"Host": origin.netloc})
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=HTTP_TIMEOUT) as response:
        if response.status != 200 or json.load(response).get("status") != "ok":
            raise ValueError("health response is not ready")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check LinkFlow liveness or database readiness")
    parser.add_argument("--ready", action="store_true", help="also check the MySQL connection")
    args = parser.parse_args()
    started = monotonic()
    try:
        probe(ready=args.ready)
    except Exception as exc:
        request_id = ""
        if isinstance(exc, HTTPError):
            reason = f"HTTP {exc.code}"
            value = exc.headers.get("X-Request-ID", "")
            if re.fullmatch(r"[0-9a-f]{32}", value):
                request_id = f" request_id={value}"
        elif isinstance(exc, URLError):
            reason = type(exc.reason).__name__
        else:
            reason = type(exc).__name__
        print(
            f"Local healthcheck failed ({reason}) duration_ms={round((monotonic() - started) * 1000)}"
            f"{request_id}",
            file=sys.stderr,
        )
        sys.exit(1)

"""Check that the Massive API key works: fetch the previous day's bar for a ticker and say only
whether the fetch succeeded.

The output is the HTTP status and how many bars came back, never a bar's values. This script
runs in GitHub Actions, whose logs are public on a public repository: printing Massive's prices
or volumes there would redistribute Massive's data, which its terms do not allow (decision D21,
2026-12-03). Market data is collected on the local machine only. An error answer's body is not
printed either (it can quote the request or the data); only its status is.

The API key is read from the MASSIVE_API_KEY environment variable:
  - locally:        set it in your shell / user environment
  - GitHub Actions: stored as a repository secret, injected by the workflow
"""
import http.client
import json
import os
import sys
import urllib.error
import urllib.request

BASE_URL = "https://api.massive.com"


def summary(status: int, data: object) -> str:
    """The one line the check prints: the HTTP status and the count of bars, nothing of their
    values (a ticker is the caller's own input, so it may be named)."""
    results = data.get("results") if isinstance(data, dict) else None
    bars = len(results) if isinstance(results, list) else 0
    return f"HTTP {status}: {bars} bar{'s' if bars != 1 else ''} received"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    api_key = os.environ.get("MASSIVE_API_KEY")
    if not api_key:
        print("MASSIVE_API_KEY is not set", file=sys.stderr)
        return 1

    ticker = argv[0] if argv else "AAPL"
    url = f"{BASE_URL}/v2/aggs/ticker/{ticker}/prev"
    # Send the key in a header rather than the URL so it never appears in logs.
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}"})

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            status = getattr(resp, "status", 200)
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        print(f"{ticker}: HTTP {e.code}: the fetch failed", file=sys.stderr)
        return 1
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
        # only the error's kind: its text can quote the answer (a BadStatusLine holds the
        # server's first line)
        print(f"{ticker}: the fetch failed ({type(e).__name__})", file=sys.stderr)
        return 1

    print(f"{ticker}: {summary(status, data)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

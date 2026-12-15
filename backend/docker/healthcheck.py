"""Container healthcheck for the API: exit 0 when ``/api/health`` answers 200.

``/api/health`` answers 503 when the database is down, which makes the container
unhealthy. Uses only the standard library, so the runtime image needs no curl.
"""

import os
import sys
import urllib.error
import urllib.request

URL = f"http://127.0.0.1:{os.environ.get('HS_PORT', '8000')}/api/health"
TIMEOUT_S = 4


def main() -> int:
    try:
        with urllib.request.urlopen(URL, timeout=TIMEOUT_S) as response:
            status = response.status
    except urllib.error.HTTPError as error:
        status = error.code
    except OSError as error:
        print(f"{URL}: {error}", file=sys.stderr)
        return 1
    if status != 200:
        print(f"{URL}: HTTP {status}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

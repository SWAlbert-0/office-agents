"""Sample the local API and gateway for a fixed interval without creating paid tasks."""

import argparse
import json
import time
from datetime import UTC, datetime
from urllib.request import urlopen


def monitor(minutes, interval, api_port=18080, *, gateway_port=18799, output=None):
    start = time.monotonic()
    failures = 0
    while True:
        result = {
            'utc': datetime.now(UTC).isoformat(),
            'seconds': round(time.monotonic() - start, 2),
        }
        for key, url in [
            ('gateway', f'http://127.0.0.1:{gateway_port}/readyz'),
            ('api', f'http://127.0.0.1:{api_port}/api/tasks'),
        ]:
            try:
                with urlopen(url, timeout=10) as response:
                    obj = json.load(response)
                    result[key] = response.status
                    if key == 'api':
                        result['tasks'] = [item['status'] for item in obj]
            except (OSError, ValueError, KeyError) as exc:
                result[key] = type(exc).__name__
                failures += 1
        print(json.dumps(result), file=output, flush=True)
        if result['seconds'] >= 60 * minutes:
            return int(failures > 0)
        time.sleep(max(0, min(interval, 60 * minutes - time.monotonic() + start)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--minutes', type=int, default=30)
    parser.add_argument('--interval', type=int, default=30)
    parser.add_argument('--api-port', type=int, default=18080)
    args = parser.parse_args()
    if not 0 < args.api_port <= 65535 or min(args.minutes, args.interval) <= 0:
        parser.error('Invalid port or duration')
    raise SystemExit(monitor(args.minutes, args.interval, args.api_port))

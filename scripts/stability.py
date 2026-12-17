"""Sample the local API and gateway for a fixed interval without creating paid tasks."""
import argparse
import json
import time
from datetime import datetime, timezone
from urllib.request import urlopen


def monitor(minutes, interval):
    start = time.monotonic()
    failures = 0
    while True:
        result = {'utc': datetime.now(timezone.utc).isoformat(), 'seconds': round(time.monotonic()-start, 2)}
        for key, url in [('gateway', 'http://127.0.0.1:18799/readyz'), ('api', 'http://127.0.0.1:18080/api/tasks')]:
            try:
                with urlopen(url, timeout=10) as response:
                    obj = json.load(response)
                    result[key] = response.status
                    if key == 'api':
                        result['tasks'] = [item['status'] for item in obj]
            except (OSError, ValueError, KeyError) as exc:
                result[key] = type(exc).__name__
                failures += 1
        print(json.dumps(result), flush=True)
        if result['seconds'] >= 60 * minutes:
            return int(failures > 0)
        time.sleep(max(0, min(interval, 60 * minutes - time.monotonic()+start)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--minutes', type=int, default=30)
    parser.add_argument('--interval', type=int, default=30)
    args = parser.parse_args()
    raise SystemExit(monitor(args.minutes, args.interval))

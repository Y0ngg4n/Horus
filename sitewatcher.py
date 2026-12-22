"""Optional public SiteWatcher history, independent of Kuma's status border."""
import json
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# No redirects: never follow a public page to a different/internal endpoint.
urlopen = build_opener(NoRedirects).open


class SiteWatcher:
    def __init__(self, config):
        self.url = config.get('url', '').rstrip('/')
        self.domains = config.get('domains', {})
        if self.url:
            parsed = urlsplit(self.url)
            if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
                    or parsed.password is not None or parsed.query or parsed.fragment):
                raise ValueError('SiteWatcher requires a public HTTPS page URL without credentials')
        self.status = self.unknown()

    def unknown(self):
        return {url: {'state': 'no_recent_data', 'percent': None, 'samples': 0}
                for url in self.domains}

    def update(self):
        if not self.url:
            return
        status = self.unknown()
        try:
            with urlopen(self.url + '/data?days=1', timeout=5) as response:
                body = response.read(2_000_001)
            if len(body) > 2_000_000:
                raise ValueError('SiteWatcher response too large')
            data = json.loads(body)
            domains = {item['domain']: item for item in data['domains']}
            for url, domain in self.domains.items():
                item = domains.get(domain, {})
                totals = item.get('totals', {})
                counts = [totals.get(key) for key in
                          ('successful', 'failed', 'unknown', 'sample_count')]
                if any(type(value) is not int or value < 0 for value in counts):
                    continue
                successful, failed, unknown, samples = counts
                if samples != successful + failed + unknown:
                    continue
                percent = totals.get('success_percent')
                if successful + failed:
                    if (type(percent) not in (int, float) or not 0 <= percent <= 100
                            or abs(percent - 100 * successful / (successful + failed)) > .01):
                        continue
                else:
                    percent = None
                state = item.get('current_state', 'no_recent_data')
                if state not in ('available', 'unavailable', 'paused', 'no_recent_data'):
                    state = 'no_recent_data'
                if not successful + failed and state != 'paused':
                    state = 'no_recent_data'
                status[url] = {'state': state, 'percent': percent, 'samples': samples}
        except (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError):
            # Replace the snapshot on failure; never retain an old healthy result.
            status = self.unknown()
        self.status = status

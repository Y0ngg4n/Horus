import json
from http.client import IncompleteRead
import unittest
from pathlib import Path
from types import SimpleNamespace
from jinja2 import Environment, FileSystemLoader, select_autoescape
from unittest.mock import patch

from sitewatcher import SiteWatcher


class SiteWatcherTests(unittest.TestCase):
    def test_domain_history_and_current_state_are_separate(self):
        provider = SiteWatcher({'url': 'https://status.example/demo',
                                'domains': {'https://app.example': 'app.example'}})
        for state in ('available', 'unavailable', 'paused', 'no_recent_data'):
            with self.subTest(state=state):
                payload = {'domains': [{'domain': 'app.example', 'current_state': state,
                           'latest_availability': 'available',
                           'totals': {'successful': 3, 'failed': 1, 'unknown': 2,
                                      'sample_count': 6, 'success_percent': 75}}]}
                with patch('sitewatcher.urlopen') as request:
                    response = request.return_value.__enter__.return_value
                    response.read.return_value = json.dumps(payload).encode()
                    provider.update()
                self.assertEqual(provider.status['https://app.example'],
                                 {'state': state, 'percent': 75, 'samples': 6})

    def test_unknown_data_never_becomes_healthy_or_down(self):
        provider = SiteWatcher({'url': 'https://status.example/demo',
                                'domains': {'app': 'app.example'}})
        for domains in ([], [{'domain': 'app.example', 'latest_availability': 'available'}],
                        [{'domain': 'app.example', 'current_state': 'available',
                          'totals': {'successful': 0, 'failed': 0, 'unknown': 4,
                                     'sample_count': 4, 'success_percent': None}}]):
            with self.subTest(domains=domains), patch('sitewatcher.urlopen') as request:
                request.return_value.__enter__.return_value.read.return_value = json.dumps(
                    {'domains': domains}).encode()
                provider.update()
                self.assertEqual(provider.status['app']['state'], 'no_recent_data')
                self.assertIsNone(provider.status['app']['percent'])
        with patch('sitewatcher.urlopen', side_effect=OSError('unreachable')):
            provider.update()
        self.assertEqual(provider.status['app'],
                         {'state': 'no_recent_data', 'percent': None, 'samples': 0})

    def test_malformed_and_oversized_responses_clear_old_snapshot(self):
        provider = SiteWatcher({'url': 'https://status.example/demo', 'domains': {'app': 'x'}})
        for body in (b'not json', b'[]', b'{"domains":[null]}', b'x' * 2_000_001):
            with self.subTest(body=body[:20]), patch('sitewatcher.urlopen') as request:
                provider.status = {'app': {'state': 'available', 'percent': 100, 'samples': 10}}
                request.return_value.__enter__.return_value.read.return_value = body
                provider.update()
                self.assertEqual(provider.status['app']['state'], 'no_recent_data')
                self.assertIsNone(provider.status['app']['percent'])

    def test_template_labels_history_without_changing_kuma_border(self):
        env = Environment(loader=FileSystemLoader(Path(__file__).parent / 'templates'),
                          autoescape=select_autoescape())
        template = env.get_template('service.html')
        ing = SimpleNamespace(url='https://app.example', uptime_kuma=-1, name='App',
                              description='', icon_url='')
        args = dict(ing=ing, showAppStatus=True, accentColor='neutral',
                    sitewatcher_url='https://status.example/demo',
                    sitewatcher_status={ing.url: {'state': 'paused', 'percent': None, 'samples': 4}})
        rendered = template.render(**args)
        self.assertIn('border-color: neutral', rendered)
        self.assertIn('SiteWatcher current: paused', rendered)
        self.assertIn('HTTP history (24h): unknown', rendered)
        self.assertIn('4 samples', rendered)
        self.assertIn('href="https://status.example/demo"', rendered)
        args['showAppStatus'] = False
        self.assertNotIn('SiteWatcher', template.render(**args))

    def test_truncated_response_clears_snapshot_and_next_poll_recovers(self):
        provider = SiteWatcher({'url': 'https://status.example/demo',
                                'domains': {'app': 'app.example'}})
        provider.status = {'app': {'state': 'available', 'percent': 100, 'samples': 10}}
        with patch('sitewatcher.urlopen') as request:
            request.return_value.__enter__.return_value.read.side_effect = IncompleteRead(b'{', 100)
            provider.update()
        self.assertEqual(provider.status['app'],
                         {'state': 'no_recent_data', 'percent': None, 'samples': 0})
        payload = {'domains': [{'domain': 'app.example', 'current_state': 'available',
                               'totals': {'successful': 1, 'failed': 0, 'unknown': 0,
                                          'sample_count': 1, 'success_percent': 100}}]}
        with patch('sitewatcher.urlopen') as request:
            request.return_value.__enter__.return_value.read.return_value = json.dumps(payload).encode()
            provider.update()
        self.assertEqual(provider.status['app'],
                         {'state': 'available', 'percent': 100, 'samples': 1})

    def test_invalid_urls_are_rejected(self):
        for url in ('http://status.example/demo', 'https://user:pass@status.example/demo',
                    'https://status.example/demo?token=x', 'file:///etc/passwd',
                    'https://status.example/demo#private'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                SiteWatcher({'url': url})

    def test_disabled_provider_does_not_fetch(self):
        with patch('sitewatcher.urlopen') as request:
            SiteWatcher({}).update()
            request.assert_not_called()


if __name__ == '__main__':
    unittest.main()

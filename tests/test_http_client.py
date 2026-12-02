import io
import os
import unittest
import urllib.error
from email.message import Message
from unittest.mock import patch, MagicMock

from gfr_curator.apis import http_client


def _ok(body=b'{"ok": true}'):
    resp = MagicMock()
    resp.read.return_value = body
    resp.__enter__.return_value = resp
    return resp


def _http_error(code, retry_after=None):
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return urllib.error.HTTPError("https://x.test/", code, "err", headers, io.BytesIO(b""))


@patch("gfr_curator.apis.http_client.time.sleep")
@patch("urllib.request.urlopen")
class TestRequest(unittest.TestCase):
    def test_sends_real_user_agent_and_params(self, mock_urlopen, _sleep):
        mock_urlopen.return_value = _ok()
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(http_client.get_json("https://x.test/api", params={"q": "seed weight"}), {"ok": True})
        req = mock_urlopen.call_args.args[0]
        self.assertEqual(req.full_url, "https://x.test/api?q=seed+weight")
        ua = req.get_header("User-agent")
        self.assertTrue(ua.startswith("gfr-curator/"))
        self.assertNotIn("Mozilla", ua)
        self.assertIn("mailto:lis@ncgr.org", ua)

    def test_retries_5xx_and_429_with_backoff_and_retry_after(self, mock_urlopen, mock_sleep):
        mock_urlopen.side_effect = [_http_error(503), _http_error(429, retry_after=7), _ok()]
        self.assertEqual(http_client.get_json("https://x.test/"), {"ok": True})
        self.assertEqual([c.args[0] for c in mock_sleep.call_args_list], [1.0, 7.0])

    def test_retries_connection_errors_then_gives_up(self, mock_urlopen, mock_sleep):
        mock_urlopen.side_effect = urllib.error.URLError("connection refused")
        with self.assertRaises(urllib.error.URLError):
            http_client.request("https://x.test/", retries=2)
        self.assertEqual(mock_urlopen.call_count, 3)

    def test_does_not_retry_timeouts(self, mock_urlopen, mock_sleep):
        for err in (TimeoutError("read timed out"), urllib.error.URLError(TimeoutError("connect timed out"))):
            mock_urlopen.reset_mock()
            mock_urlopen.side_effect = err
            with self.assertRaises(type(err)):
                http_client.request("https://x.test/")
            self.assertEqual(mock_urlopen.call_count, 1)
        mock_sleep.assert_not_called()

    def test_does_not_retry_client_errors(self, mock_urlopen, mock_sleep):
        mock_urlopen.side_effect = _http_error(404)
        with self.assertRaises(urllib.error.HTTPError):
            http_client.request("https://x.test/")
        self.assertEqual(mock_urlopen.call_count, 1)
        mock_sleep.assert_not_called()

    def test_post_json(self, mock_urlopen, _sleep):
        mock_urlopen.return_value = _ok(b'{"data": 1}')
        self.assertEqual(http_client.post_json("https://x.test/graphql", {"query": "{}"}), {"data": 1})
        req = mock_urlopen.call_args.args[0]
        self.assertEqual(req.data, b'{"query": "{}"}')
        self.assertEqual(req.get_header("Content-type"), "application/json")


class TestNcbi(unittest.TestCase):
    def test_params_without_key(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(http_client.ncbi_params(db="gene"), {"db": "gene", "tool": "gfr-curator", "email": "lis@ncgr.org"})

    def test_params_with_key(self):
        with patch.dict(os.environ, {"NCBI_API_KEY": "abc"}, clear=True):
            params = http_client.ncbi_params(db="gene")
        self.assertEqual(params["api_key"], "abc")
        self.assertEqual(params["email"], "lis@ncgr.org")

    @patch("gfr_curator.apis.http_client.time.sleep")
    def test_eutils_requests_are_spaced_out(self, mock_sleep):
        http_client._last_request_at.clear()
        with patch.dict(os.environ, {}, clear=True):
            http_client._throttle(http_client.NCBI_EUTILS_HOST)
            http_client._throttle(http_client.NCBI_EUTILS_HOST)
            http_client._throttle("www.ebi.ac.uk")
        self.assertEqual(mock_sleep.call_count, 1)
        self.assertGreater(mock_sleep.call_args.args[0], 0.3)


if __name__ == "__main__":
    unittest.main()

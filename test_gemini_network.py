import socket
import ssl
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

from assistant import gemini_failure
import gemini_network as network


class NetworkTests(unittest.TestCase):
    def test_dns_failure_does_not_open_socket(self):
        with patch.object(network.socket, "getaddrinfo", side_effect=socket.gaierror):
            with patch.object(network.socket, "socket") as connect:
                self.assertEqual(network.direct_transport(),
                                 {"dns": "failed", "tcp": "not_run", "tls": "not_run"})
        connect.assert_not_called()

    def test_tls_failure_is_separate_from_successful_tcp(self):
        address = (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 443))
        with patch.object(network.socket, "getaddrinfo", return_value=[address]):
            with patch.object(network.socket, "socket", return_value=MagicMock()):
                with patch.object(network.ssl, "create_default_context") as context:
                    context.return_value.wrap_socket.side_effect = ssl.SSLCertVerificationError
                    self.assertEqual(network.direct_transport(),
                                     {"dns": "ok", "tcp": "ok", "tls": "certificate_error"})

    def test_key_free_error_labels_distinguish_http_and_transport(self):
        for code, label in ((401, "authorization_401"), (503, "http_503")):
            with HTTPError("https://example.invalid", code, "", {}, None) as response:
                self.assertEqual(gemini_failure(response), label)
        self.assertEqual(gemini_failure(URLError(TimeoutError())), "timeout")
        self.assertEqual(gemini_failure(URLError(socket.gaierror())), "dns")

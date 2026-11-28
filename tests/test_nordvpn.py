import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from vpn_manager import nordvpn

AT = nordvpn.Country(14, "AT", "Austria")


def opener_returning(data: bytes):
    return lambda request, timeout: io.BytesIO(data)


class NordVpnTests(unittest.TestCase):
    def test_each_country_is_offered_in_both_variants(self):
        keys = [s.key for s in nordvpn.selections([AT])]
        self.assertEqual(keys, ["AT", "AT_2.6"])

    def test_countries_are_sorted_by_code(self):
        data = json.dumps(
            [{"id": 2, "code": "DE", "name": "Germany"}, {"id": 14, "code": "AT", "name": "Austria"}]
        ).encode()
        self.assertEqual([c.code for c in nordvpn.parse_countries(data)], ["AT", "DE"])

    def test_unexpected_answer_raises_nord_error(self):
        for data in (b"<html>", b'{"errors": 1}'):
            with self.assertRaises(nordvpn.NordError):
                nordvpn.parse_countries(data)
            with self.assertRaises(nordvpn.NordError):
                nordvpn.parse_hostnames(data)

    def test_suspicious_hostnames_are_dropped(self):
        data = json.dumps(
            [{"hostname": "at1.nordvpn.com"}, {"hostname": "../x.nordvpn.com"}]
        ).encode()
        self.assertEqual(nordvpn.parse_hostnames(data), ["at1.nordvpn.com"])

    def test_config_url_for_protocol_and_variant(self):
        self.assertEqual(
            nordvpn.build_config_url("at1.nordvpn.com", "tcp", True),
            f"{nordvpn.DOWNLOAD_BASE}/ovpn_tcp/servers/at1.nordvpn.com.tcp_2.6.ovpn",
        )
        self.assertEqual(
            nordvpn.config_filename("at1.nordvpn.com", "udp", False), "at1.nordvpn.com.udp.ovpn"
        )

    def test_servers_url_filters_country_protocol_and_standard_servers(self):
        url = nordvpn.build_servers_url(14, "tcp", 3)
        for part in ("country_id%5D=14", "openvpn_tcp", "legacy_standard", "limit=3"):
            self.assertIn(part, url)

    def test_network_error_raises_nord_error(self):
        def broken(request, timeout):
            raise urllib.error.URLError("offline")

        with self.assertRaises(nordvpn.NordError):
            nordvpn.fetch("https://example.invalid", broken)

    def test_download_writes_only_real_configs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = nordvpn.download_config(
                "at1.nordvpn.com", "udp", False, Path(tmp), opener_returning(b"client\nremote a 1\n")
            )
            self.assertEqual(path.name, "at1.nordvpn.com.udp.ovpn")
            with self.assertRaises(nordvpn.NordError):
                nordvpn.download_config(
                    "at2.nordvpn.com", "udp", False, Path(tmp), opener_returning(b"<html>")
                )
            self.assertEqual(len(list(Path(tmp).iterdir())), 1)


if __name__ == "__main__":
    unittest.main()

"""NordVPN: Länder und Server abfragen, OpenVPN-Konfigurationen herunterladen.

Reine Builder/Parser plus `fetch()` als einzige Netzwerkstelle mit
injizierbarem `opener`. Kein `snack`, nur Standardbibliothek. Die API ist
öffentlich (ohne Login), aber nicht offiziell dokumentiert.
"""

from __future__ import annotations

import http.client
import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

API_BASE = "https://api.nordvpn.com/v1"
DOWNLOAD_BASE = "https://downloads.nordcdn.com/configs/files"

PROTOCOLS = ("udp", "tcp")
SUFFIX_26 = "_2.6"
TIMEOUT = 30
USER_AGENT = "vpn-tui"

# Hostnamen landen in URL und Dateiname – deshalb nur dieses Muster zulassen.
_HOSTNAME = re.compile(r"[a-z0-9-]+\.nordvpn\.com")


class NordError(RuntimeError):
    pass


@dataclass(frozen=True)
class Country:
    id: int
    code: str
    name: str


@dataclass(frozen=True)
class Selection:
    """Ein Eintrag der Länderliste: Land plus Konfigurationsvariante."""

    country: Country
    v26: bool

    @property
    def key(self) -> str:
        return self.country.code + (SUFFIX_26 if self.v26 else "")


def selections(countries: list[Country]) -> list[Selection]:
    """Je Land beide Varianten direkt untereinander: AT, AT_2.6, ..."""
    return [Selection(country, v26) for country in countries for v26 in (False, True)]


def parse_countries(data: bytes) -> list[Country]:
    try:
        countries = [Country(int(c["id"]), str(c["code"]), str(c["name"])) for c in json.loads(data)]
    except (ValueError, TypeError, KeyError) as exc:
        raise NordError(f"Länderliste hat ein unerwartetes Format: {exc!r}") from exc
    return sorted(countries, key=lambda c: c.code)


def parse_hostnames(data: bytes) -> list[str]:
    try:
        hostnames = [str(server["hostname"]) for server in json.loads(data)]
    except (ValueError, TypeError, KeyError) as exc:
        raise NordError(f"Serverliste hat ein unerwartetes Format: {exc!r}") from exc
    return [h for h in hostnames if _HOSTNAME.fullmatch(h)]


def build_countries_url() -> str:
    return f"{API_BASE}/servers/countries"


def build_servers_url(country_id: int, protocol: str, limit: int) -> str:
    """Empfohlene Server eines Landes; `limit=0` liefert alle.

    Nur Standard-Server – Dedicated IP, Double VPN und Onion bleiben außen vor.
    """
    query = {
        "filters[country_id]": country_id,
        "filters[servers_technologies][identifier]": f"openvpn_{protocol}",
        "filters[servers_groups][identifier]": "legacy_standard",
        "limit": limit,
    }
    return f"{API_BASE}/servers/recommendations?{urllib.parse.urlencode(query)}"


def config_filename(hostname: str, protocol: str, v26: bool) -> str:
    """Dateiname wie bei NordVPN – ohne `.ovpn` zugleich der Verbindungsname."""
    return f"{hostname}.{protocol}{SUFFIX_26 if v26 else ''}.ovpn"


def build_config_url(hostname: str, protocol: str, v26: bool) -> str:
    return f"{DOWNLOAD_BASE}/ovpn_{protocol}/servers/{config_filename(hostname, protocol, v26)}"


def fetch(url: str, opener=urllib.request.urlopen) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with opener(request, timeout=TIMEOUT) as response:
            return response.read()
    except (OSError, http.client.HTTPException) as exc:
        raise NordError(f"Abruf fehlgeschlagen: {exc}") from exc


def list_countries(opener=urllib.request.urlopen) -> list[Country]:
    return parse_countries(fetch(build_countries_url(), opener))


def list_hostnames(
    country_id: int, protocol: str, limit: int, opener=urllib.request.urlopen
) -> list[str]:
    return parse_hostnames(fetch(build_servers_url(country_id, protocol, limit), opener))


def download_config(
    hostname: str, protocol: str, v26: bool, folder: Path, opener=urllib.request.urlopen
) -> Path:
    data = fetch(build_config_url(hostname, protocol, v26), opener)
    # Eine Fehlerseite mit Status 200 darf nicht als Konfiguration durchgehen.
    if not re.search(rb"^remote ", data, re.MULTILINE):
        raise NordError("Antwort ist keine OpenVPN-Konfiguration.")
    path = Path(folder) / config_filename(hostname, protocol, v26)
    path.write_bytes(data)
    return path

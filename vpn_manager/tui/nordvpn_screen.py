"""Screen: OpenVPN-Konfigurationen direkt von NordVPN laden und importieren."""

from __future__ import annotations

import tempfile

from vpn_manager import credentials as creds
from vpn_manager import importer, nmcli, nordvpn
from vpn_manager.tui import common, import_screen

TITLE = "NordVPN-Import"
# So viele Fehlschläge in Folge gelten als "kein Netz" statt als Einzelfall.
MAX_CONSECUTIVE_FAILURES = 5


def _pick_selections(screen, countries) -> list[nordvpn.Selection]:
    everything = nordvpn.selections(countries)
    mode = common.choose(
        screen,
        TITLE,
        "Welche Länder?",
        [
            ("Einzelne Einträge markieren", "pick"),
            ("Alle Länder (klassisch)", "all"),
            ("Alle Länder (2.6)", "all26"),
        ],
    )
    if mode is None:
        return []
    if mode != "pick":
        return [s for s in everything if s.v26 == (mode == "all26")]

    chosen = common.pick_connections(
        screen,
        [s.key for s in everything],
        TITLE,
        "Länder markieren (Leertaste):",
        "Weiter",
        "next",
        labels={s.key: f"{s.key:<7} {s.country.name}" for s in everything},
        empty_text="Kein Land markiert.",
    )
    return [s for s in everything if s.key in chosen]


def _ask_limit(screen) -> int | None:
    value = common.prompt_text(
        screen,
        TITLE,
        "Leer lassen, um alle Server zu importieren.\n"
        "Optional: Anzahl pro Eintrag begrenzen (die von NordVPN empfohlenen).",
        "Anzahl (optional):",
    )
    if value is None:
        return None
    value = value.strip()
    if not value:
        return 0  # keine Begrenzung
    if not value.isdecimal():
        common.info(screen, "Fehler", f"'{value}' ist keine Anzahl.")
        return None
    return int(value)


def _collect(screen, chosen, protocol, limit):
    """Rückgabe: ([(hostname, v26)], Fehlermeldungen)."""
    wanted, errors = [], []
    hostnames_by_country = {}  # AT und AT_2.6 teilen sich eine Serverliste.
    failures = 0
    for number, selection in enumerate(chosen, 1):
        country = selection.country
        common.status(screen, TITLE, f"Serverliste {number}/{len(chosen)}: {selection.key}")
        if country.id not in hostnames_by_country:
            try:
                hostnames_by_country[country.id] = nordvpn.list_hostnames(country.id, protocol, limit)
                failures = 0
            except nordvpn.NordError as exc:
                errors.append(f"{selection.key}: {exc}")
                failures += 1
                if failures >= MAX_CONSECUTIVE_FAILURES:
                    errors.append("Abbruch nach mehreren Fehlern in Folge.")
                    break
                continue
        hostnames = hostnames_by_country[country.id]
        if not hostnames:
            errors.append(f"{selection.key}: keine passenden Server")
        wanted.extend((hostname, selection.v26) for hostname in hostnames)
    return wanted, errors


def _download(screen, wanted, protocol, folder):
    """Rückgabe: (ImportItems, Fehlermeldungen)."""
    items, errors = [], []
    failures = 0
    for number, (hostname, v26) in enumerate(wanted, 1):
        filename = nordvpn.config_filename(hostname, protocol, v26)
        common.status(screen, TITLE, f"Download {number}/{len(wanted)}: {filename}")
        try:
            path = nordvpn.download_config(hostname, protocol, v26, folder)
        except (nordvpn.NordError, OSError) as exc:
            errors.append(f"{filename}: FEHLER beim Download - {exc}")
            failures += 1
            if failures >= MAX_CONSECUTIVE_FAILURES:
                errors.append("Abbruch nach mehreren Fehlern in Folge.")
                break
            continue
        failures = 0
        items.append(importer.ImportItem(path, "openvpn"))
    return items, errors


def run(screen, dry_run: bool) -> None:
    protocol = common.choose(
        screen, TITLE, "Protokoll:", [(p.upper(), p) for p in nordvpn.PROTOCOLS]
    )
    if protocol is None:
        return

    common.status(screen, TITLE, "Länderliste wird geladen ...")
    try:
        countries = nordvpn.list_countries()
    except nordvpn.NordError as exc:
        common.info(screen, "Fehler", str(exc))
        return

    chosen = _pick_selections(screen, countries)
    if not chosen:
        return
    limit = _ask_limit(screen)
    if limit is None:
        return

    wanted, errors = _collect(screen, chosen, protocol, limit)
    try:
        known = import_screen.connection_snapshot()
    except nmcli.NmcliError as exc:
        common.info(screen, "Fehler", f"Verbindungsliste nicht lesbar:\n{exc}")
        return

    # Vorhandene Verbindungen gar nicht erst herunterladen.
    existing = set(known.values())
    missing = [
        (hostname, v26)
        for hostname, v26 in wanted
        if nordvpn.config_filename(hostname, protocol, v26).removesuffix(".ovpn") not in existing
    ]
    skipped = len(wanted) - len(missing)
    if not missing:
        lines = errors + [f"Nichts zu importieren, bereits vorhanden: {skipped}"]
        common.info(screen, TITLE, "\n".join(lines))
        return

    summary = f"Zu importieren: {len(missing)} OpenVPN-Verbindung(en) ({protocol.upper()})."
    if skipped:
        summary += f"\nBereits vorhanden, wird übersprungen: {skipped}"
    if errors:
        summary += f"\nEinträge ohne Serverliste oder Server: {len(errors)}"
    if not common.confirm(screen, "Import bestätigen", summary + "\n\nJetzt importieren?"):
        return

    try:
        profiles = creds.load_profiles()
    except creds.CredentialsFileError as exc:
        common.info(screen, "Warnung", f"{exc}\n\nImport läuft ohne Zugangsdaten weiter.")
        profiles = {}
    name = common.pick_profile(
        screen, profiles, title="NordVPN-Service-Zugangsdaten (optional)"
    )
    profile = profiles[name] if name else None

    # NetworkManager legt die Zertifikate beim Import selbst ab, die
    # heruntergeladenen Dateien werden danach nicht mehr gebraucht.
    with tempfile.TemporaryDirectory(prefix="vpn-tui-nord-") as folder:
        items, download_errors = _download(screen, missing, protocol, folder)
        results = import_screen.import_items(
            screen, items, known, profile, dry_run, title=TITLE
        )

    # Probleme nach oben: bei langen Listen gingen sie sonst unter.
    problems = errors + download_errors + [r for r in results if ": OK (" not in r]
    successes = [r for r in results if ": OK (" in r]
    header = f"Erfolgreich: {len(successes)}, Probleme: {len(problems)}"
    common.info(screen, "Import abgeschlossen", "\n".join([header, *problems, *successes]))

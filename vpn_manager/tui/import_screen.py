"""Screen: Ordner mit *.ovpn/*.conf-Dateien in einem Rutsch importieren."""

from __future__ import annotations

from pathlib import Path

from vpn_manager import credentials as creds
from vpn_manager import importer, nmcli
from vpn_manager.tui import common


def connection_snapshot() -> dict[str, str]:
    """{uuid: name} aller Verbindungen – lesend, läuft auch im Dry-Run echt."""
    result = nmcli.run_nmcli(nmcli.build_uuid_list_command(), dry_run=False)
    return nmcli.parse_uuid_list(result.stdout)


def import_items(
    screen, items, known: dict[str, str], profile, dry_run: bool, title: str = "Import"
) -> list[str]:
    """Importiert `items` und liefert je Datei eine Ergebniszeile.

    `known` ist der Stand von `connection_snapshot()` vor dem Import. Jede neue
    Verbindung bekommt autoconnect=no und optional die Zugangsdaten aus `profile`.
    """
    results = []
    existing_names = set(known.values())
    for number, item in enumerate(items, 1):
        common.status(screen, title, f"Import {number}/{len(items)}: {item.path.name}")
        # Auch Dateien gleichen Stamms im selben Ordner (test.conf + test.ovpn)
        # kollidieren – deshalb wird existing_names im Lauf mitgeführt.
        if item.path.stem in existing_names:
            results.append(
                f"{item.path.name}: übersprungen – Verbindung '{item.path.stem}' existiert bereits"
            )
            continue

        try:
            nmcli.run_nmcli(
                nmcli.build_import_command(item.conn_type, str(item.path)), dry_run=dry_run
            )
        except nmcli.NmcliError as exc:
            results.append(f"{item.path.name}: FEHLER beim Import - {exc}")
            continue

        if dry_run:
            identifier = name = item.path.stem
        else:
            try:
                current = connection_snapshot()
            except nmcli.NmcliError as exc:
                results.append(f"{item.path.name}: Import OK, Verbindungsliste nicht lesbar - {exc}")
                continue
            created = nmcli.new_connections(known, current)
            known = current
            if not created:
                results.append(f"{item.path.name}: Import lief durch, neue Verbindung nicht gefunden")
                continue
            # Adressierung über die UUID: eindeutig auch bei doppelten Namen.
            identifier, name = created[0]

        existing_names.add(name)

        try:
            nmcli.ensure_autoconnect_off(identifier, dry_run=dry_run)
        except nmcli.NmcliError as exc:
            results.append(
                f"{item.path.name}: Import OK ({name}), aber autoconnect konnte NICHT "
                f"deaktiviert werden - {exc}"
            )
            continue

        try:
            if item.conn_type == "openvpn" and profile is not None:
                data_cmd, secret_cmd = nmcli.build_openvpn_credentials_commands(
                    identifier, profile.username, profile.password
                )
                nmcli.run_nmcli(data_cmd, dry_run=dry_run)
                nmcli.run_nmcli(secret_cmd, dry_run=dry_run)
            results.append(f"{item.path.name}: OK ({name})")
        except nmcli.NmcliError as exc:
            results.append(f"{item.path.name}: Import OK ({name}), Zugangsdaten FEHLER - {exc}")

    return results


def run(screen, dry_run: bool) -> None:
    folder_str = common.prompt_text(
        screen,
        "Import",
        "Aus welchem Ordner sollen die Konfigurationsdateien importiert werden?\n"
        "(*.ovpn für OpenVPN, *.conf für WireGuard)",
        "Ordner:",
    )
    if not folder_str:
        return
    folder = Path(folder_str).expanduser()
    if not folder.is_dir():
        common.info(screen, "Fehler", f"'{folder}' ist kein Ordner.")
        return

    items = importer.scan_folder(folder)
    if not items:
        common.info(screen, "Import", "Keine *.ovpn/*.conf-Dateien in diesem Ordner gefunden.")
        return

    try:
        known = connection_snapshot()
    except nmcli.NmcliError as exc:
        common.info(screen, "Fehler", f"Verbindungsliste nicht lesbar:\n{exc}")
        return

    # NetworkManager benennt importierte Verbindungen nach dem Dateinamen ohne
    # Endung – gibt es die schon, wird die Datei gar nicht erst importiert.
    existing_names = set(known.values())
    to_import = [i for i in items if i.path.stem not in existing_names]
    skipped_count = len(items) - len(to_import)

    if not to_import:
        common.info(
            screen,
            "Import",
            f"Alle {len(items)} Datei(en) existieren bereits als Verbindung – nichts zu tun.",
        )
        return

    ovpn_count = sum(1 for i in to_import if i.conn_type == "openvpn")
    wg_count = sum(1 for i in to_import if i.conn_type == "wireguard")

    summary = f"Zu importieren: {wg_count} WireGuard-, {ovpn_count} OpenVPN-Datei(en)."
    if skipped_count:
        summary += f"\nBereits vorhanden, wird übersprungen: {skipped_count}"
    if ovpn_count == 0:
        summary += "\n(WireGuard verwendet keine Zugangsdaten.)"
    if not common.confirm(screen, "Import bestätigen", summary + "\n\nJetzt importieren?"):
        return

    profile = None
    if ovpn_count > 0:
        try:
            profiles = creds.load_profiles()
        except creds.CredentialsFileError as exc:
            common.info(screen, "Warnung", f"{exc}\n\nImport läuft ohne Zugangsdaten weiter.")
            profiles = {}
        chosen = common.pick_profile(screen, profiles, title="Zugangsdaten für OpenVPN (optional)")
        if chosen:
            profile = profiles[chosen]

    results = import_items(screen, items, known, profile, dry_run)
    common.info(screen, "Import abgeschlossen", "\n".join(results))

Tests mit Python 3.11/3.13 und installiertem `cryptography`, Perl und GNU coreutils ausführen: `python3 tests/test_release.py`, `python3 tests/test_hap_ui.py`, `python3 tests/test_upgrade.py`. Es werden synthetische Kopplungsdaten und temporäre Verzeichnisse verwendet. Keine echten Gateway-Schlüssel oder Hardwarezugriffe.

Pairing-Bootstrap gegen die gemeldete `TransportNotSupportedError` ohne
Hardware und Fremdpakete prüfen: `python3 tests/test_aio_hap_pairing_bootstrap.py`.

Neuer Test für echte Controller-Registrierung/Schlüssel-Persistenz und den
Fehler nach erfolgreich begonnenem Pairing (einschliesslich eines fehlenden
`log`-Imports im Web-CGI):
`python3 tests/test_aio_hap_pairing_bootstrap.py`
`python3 tests/test_failed_pairing_recovery.py`

Ein KIG/KIX-Hardwaretest und die tatsächliche Kompatibilität der installierten
`aiohomekit`-Abhängigkeiten sind damit weiterhin nicht bewiesen.

Mapping-/Eventstream-Integrationsprüfung (15.11.2026) zusätzlich:

- `python3 tests/test_hap_device_mapping_integration.py`
  - automatische Zuordnung nur bei Eindeutigkeit, manuelle Zuordnung über gerendertes CGI,
    Lernmodus mit Bestätigung, Re-Pair-Invalidierung, lokale Direktsteuerung,
    Sofortanzeige der lokalen Istposition, CSRF.
- `python3 tests/test_event_udp_mapping.py`
  - sendet keine echten UDP-Pakete; prüft Nutzlast, Port, Präfix,
    geänderte Werte, Auswahl und tatsächliche Ist- statt Zielposition.

Der echte KIG300/KIX300-Hardwaretest bleibt davon unberührt.

Testbuild 1.9.1 – zusätzliche Offline-Regressionen:

- `python3 tests/test_install_upgrade_single_pass.py`: Neuinstallation / Upgrade-Hook-Reihenfolge, persistente Daten und einmalige Abhängigkeitsprüfung.
- `python3 tests/test_aio_install_reuse.py`: Installationsskript mit synthetischen Python-Modulen und simuliertem pip, fehlende / falsche / korrekte Version.
- `python3 tests/test_partial_cloud_heartbeat.py`: Teilantwort, Heartbeat-Toleranz, Recovery, unveränderte Geräte-/Mapping-/UDP-Daten, Statusseite.
- `python3 tests/test_scheduler_retry.py`: Original-Scheduler mit simuliertem Worker, Fehler-Retry und Rückkehr zum normalen Intervall.

Keine neuen Hardware- oder echten pip-Netzwerk-Tests; Praxistest auf LoxBerry bleibt erforderlich.

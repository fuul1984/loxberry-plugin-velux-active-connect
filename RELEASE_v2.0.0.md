# VELUX Active Connect 2.0.0 — FINAL

**Gemeinsamer Release für KIX300 und KIG300 · LoxBerry ab 4.0.0**

Nach 1.5.0 erweitert und stabilisiert Version 2.0.0 die lokale HomeKit-/HAP-Integration, die Steuerung und den cloudbasierten Statusabruf.

## Neuerungen gegenüber 1.5.0

- **KIG300/KIX300 sicher aktualisieren:** Bestehende HomeKit-Schlüssel, Cloud-Tokens, Gateway-Zuordnung, Signierdaten, UDP-Auswahl und individuelle Gerätezuordnungen bleiben bei normalen Plugin-Updates erhalten. Die Migrationsprüfung überschreibt keine mehrdeutigen Zuordnungen.
- **Verbesserte lokale Verbindung:** Vorhandene HomeKit-Kopplung auch ohne funktionierende mDNS-Erkennung authentifiziert prüfen. Keine automatische Neukopplung oder Gateway-Rücksetzung. Eventstream-/UDP-Listener werden als `loxberry` gestartet und überwacht.
- **Schnellere Updates:** Die installierte `aiohomekit`-Umgebung wird nach der Wiederherstellung der persistenten Daten geprüft und bei Eignung wiederverwendet; fehlende Abhängigkeiten werden bei Bedarf installiert.
- **Fehlertolerante Cloud-Abfrage:** Unvollständige Statusantworten verwerfen statt funktionierende Geräte/Werte zu löschen. Heartbeat mit konfigurierbarer Fehlerschwelle (`velux.heartbeat=1/0`), schneller Wiederholung und automatischer Rückkehr zu 1 nach Erholung. Der lokale Eventstream läuft unabhängig weiter.
- **Mobile UDP-Auswahl und Diagnosen:** Lesbare Tabellen und Checkboxen auf Smartphones, gatewayneutrale Cloud-Fehlermeldungen und sichtbarer Warnzustand bei Teilabrufen.
- **Loxone-kompatible Automatikanzeige:** `manual`/`algo_disabled` → `0`, `algo_available` → `1`, `algo_active` → `2` als UDP-Zustand. Cloudbasierte Wiederaufnahme der VELUX-Automatik bleibt erhalten.

## Steuerung und Verhalten

- Öffnen, Schliessen und Position 0–100 lokal über HAP, sofern dem Gerät eindeutig zugeordnet; Cloud-Fallback.
- STOP und VELUX-Automatik über Cloud.
- UDP-Befehle: `velux.cmd.dachfenster_bad.open=1`, `.close=1`, `.stop=1`, `.position=50` und `velux.cmd.velux_active.automation=1` (Namen sind installationsabhängig).
- **Keine Ersatzwerte:** Bei Cloud-Störung bleiben letzte gültige Cloud-Werte erhalten, während lokale HomeKit-Werte weiterhin gesendet werden; Heartbeat zeigt die Cloud-Statusabfrage an. Insbesondere Regen-/Automatikwerte können bis zur Erholung veraltet sein.

## Hinweise

Vor dem Upgrade ein LoxBerry-Backup erstellen. Nach der Installation Eventstream, HAP-Verbindungsstatus und UDP kontrollieren. **Bei bestehender Kopplung weder HomeKit zurücksetzen noch neu koppeln.** Für eine Neuinstallation oder einen vollständig neu aufgesetzten LoxBerry muss die Kopplung erneut hergestellt oder aus einem passenden Backup wiederhergestellt werden.

## Teststand und Grenzen

- KIX300: Updates, HAP-Pairing, Position, UDP, Automatik und Cloud-Recovery im Praxistest bestätigt.
- KIG300: Eventstream, lokale Steuerung und UDP durch Community-Tester bestätigt; manuelle Zuordnung ist möglich.
- Offline-Regressionen decken Installationshooks, Abhängigkeits-Reuse, Migration, Mapping, Heartbeat, Scheduler und UI ab.
- Vollständige frische KIG300-Neuinstallation mit mehreren mehrdeutigen Aktoren nicht unabhängig bestätigt; kein neues Feedback vom entsprechenden Community-Tester.
- Ein vollständiger Geräte-Neustart nach Einspielen der letzten RC2 wurde nicht erneut durchgeführt. Reboot mit Vorgängerversion getestet.

## Links

Repository: https://github.com/fuul1984/loxberry-plugin-velux-active-connect

Release-Seite (nach Veröffentlichung): https://github.com/fuul1984/loxberry-plugin-velux-active-connect/releases/tag/v2.0.0

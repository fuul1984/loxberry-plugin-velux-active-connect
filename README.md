# VELUX Active Connect

VELUX Active Connect verbindet VELUX ACTIVE / VELUX App Control mit LoxBerry und Loxone. Das Plugin erkennt Homes, Räume und Geräte, überträgt ausgewählte Statuswerte per UDP an Loxone und ermöglicht – abhängig vom Gerät – die Steuerung von Fenstern sowie die Wiederaufnahme der VELUX-Automatik.

## Aktuelle Version

**2.0.0 FINAL**  
Minimum LoxBerry: **4.0.0**

## In 1.5.0 eingeführte Funktionen

- Lokaler HomeKit/HAP-Eventstream für KIX300 und KIG300 mit automatischer Zuordnung der Gerätewerte.
- Lokale Positionssteuerung (AUF/ZU/Position) mit Cloud-Fallback; STOP und Automatik weiterhin über Cloud.
- Automatisches, persistentes Multi-Aktor-Mapping mit Selbstkorrektur für Fenster und Rollläden.
- Eventstream-Werte für Temperatur, Feuchtigkeit, CO₂ und Position; bestehende UDP-Namen bleiben erhalten.
- Neu strukturierte Einstellungen für Cloud, lokale Verbindung und Loxone-UDP.

## Funktionen

- VELUX ACTIVE Cloud-Anbindung
- Automatische Home-, Raum- und Geräteerkennung
- Gateway-Kopplung für signierte Steuerbefehle
- Token-Erneuerung über Refresh-Token mit nachvollziehbarem Login-Fallback
- Temperatur, Feuchtigkeit, CO₂, Helligkeit, Luftqualität und weitere von VELUX gemeldete Werte
- Regenstatus, sofern von VELUX bereitgestellt
- Frei wählbare UDP-Rückmeldungen für Loxone
- Wahlweise alle Werte oder nur Änderungen senden
- Boolean-Werte konsistent als `1/0`
- Heartbeat
- UDP-Steuerung Loxone → VELUX mit Prüfung erlaubter Absender
- Fenstersteuerung: AUF, STOP, ZU und Position, sofern unterstützt
- Wiederaufnahme der VELUX ACTIVE Automatik
- Plugin Aktiv/Inaktiv
- Scheduler → Worker mit Lock gegen parallele API-Läufe
- Dauerhafter UDP-Listener mit Watchdog/Restart
- Update-sichere Konfiguration, UDP-Auswahl und Gateway-Daten
- Zentrale Versionsanzeige aus `plugin.cfg`
- Loxone-Export mit konfiguriertem Präfix und individuellen UDP-Namen
- Lesbare, kontrastreiche Weboberfläche in allen Button-/Navigationszuständen
- GitHub AutoUpdate
- Logging und Diagnose

## Architektur

Periodische Abfragen laufen über:

```text
cron.01min -> Scheduler -> Intervallprüfung -> Worker -> VELUX API -> UDP an Loxone
```

Steuerbefehle laufen über:

```text
Loxone -> UDP -> Listener/Daemon -> Validierung/Absenderprüfung -> VELUX API
```

Die CGI-Seiten dienen ausschließlich der Oberfläche und interaktiven Aktionen; periodische Hintergrundlogik läuft nicht im CGI.

## Loxone UDP-Steuerung

```text
velux.cmd.dachfenster_bad.open=1
velux.cmd.dachfenster_bad.stop=1
velux.cmd.dachfenster_bad.close=1
velux.cmd.dachfenster_bad.position=50
velux.cmd.velux_active.automation=1
```

Die Automatisierung wird über `mode=algo_available` wieder freigegeben. Der Textstatus bleibt intern erhalten; über UDP wird `module.<gerät>.mode` numerisch ausgegeben: `manual`/`algo_disabled` = `0`, `algo_available` = `1`, `algo_active` = `2`. Unbekannte Zustände bleiben unverändert.

UDP-Rückmeldungen werden als `key=value` übertragen, zum Beispiel:

```text
velux.module.velux_gateway.reachable=1
velux.room.bad.temperature=23.7
```

## Installation

Die Datei `VELUX_Active_Connect_v2.0.0.zip` aus dem GitHub Release über die LoxBerry-Pluginverwaltung installieren. Vorher ein externes LoxBerry-Backup erstellen. Beim Upgrade alle Einstellungen/Kopplungen beibehalten, nicht neu koppeln. Bei echter Neuinstallation Zugangsdaten/Miniserver konfigurieren und den HAP-Pairing- oder Backup-Weg wählen.

## Dokumentation

Die vollständige LoxWiki-/DokuWiki-Seite liegt unter:

```text
wiki/velux_active_connect.txt
```

## AutoUpdate

Nach erfolgreicher GitHub-Veröffentlichung zeigen Stable- und Vorabkanal auf Release `v2.0.0`. Das Release-Asset muss vor dem Veröffentlichen der Feeds existieren und herunterladbar sein.

## Repository

https://github.com/fuul1984/loxberry-plugin-velux-active-connect

## Lizenz / Community

Community-Projekt für LoxBerry. VELUX und Netatmo sind Marken ihrer jeweiligen Rechteinhaber. Dieses Projekt ist nicht mit VELUX oder Netatmo verbunden.


## Version 1.1.24 – Loxone/Automatik-Integration

- KIX 300 und KIG 300 werden unterstützt; KIG-300-Gateway-Kopplung erfolgt zweistufig mit lokaler Schlüsselabfrage.
- UDP-Status `velux.module.<gerät>.mode`: `0=algo_disabled`, `1=algo_available`, `2=algo_active`.
- Automatik-Steuerung bleibt separat: `velux.cmd.velux_active.automation=\v` mit `\v=1`.
- Loxone-Steuerbeispiele verwenden einheitlich `=\v`: `open/close/stop` mit Wert 1, `position` mit 0–100.

## Neu in 2.0.0

- Sichere HomeKit/HAP-Migration für KIX300 und KIG300; authentifizierte Kopplungsdiagnose trotz mDNS-Ausfall.
- Besseres Auto-Mapping bei eindeutiger Geräteerkennung; manuelle Zuordnung hat Vorrang.
- Optimierte Installation: existierende Python-/aiohomekit-Umgebung wird wiederverwendet.
- Teilantworten aus der Cloud löschen keine guten Werte; `velux.heartbeat=0` nach Fehlerschwelle, automatische Erholung.
- Local-first: HomeKit-Werte und Statusänderungen laufen auch weiter, wenn der Cloud-Heartbeat 0 ist.
- Mobile UDP-Ansicht korrigiert; `mode` für Loxone 0/1/2.
- Keine künstlichen Ersatzwerte (`-9999`): Cloud-Werte bleiben ggf. als letzte gültige Werte stehen, bis neue geliefert werden.

Details, Grenzen und Hinweise: [Release Notes](RELEASE_v2.0.0.md), [Changelog](CHANGELOG.md) und [DokuWiki](wiki/velux_active_connect.txt).

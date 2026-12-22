# Sicherheitskonzept

Forma verarbeitet Gesundheitsdaten (besondere Kategorien nach Art. 9 DSGVO). Die Maßnahmen unten gelten für den Code in diesem Repository. Der Betrieb (Netz, Backups, Updates) liegt bei der Person, die Forma hostet. Empfehlungen dazu stehen im [README](README.md#wichtig-für-den-betrieb).

## Schwachstellen melden

Bitte **keine öffentlichen Issues** für Sicherheitslücken. Nutze stattdessen die Funktion *„Report a vulnerability“* (GitHub Private Vulnerability Reporting) dieses Repositorys. Wir bestätigen den Eingang innerhalb von 7 Tagen und veröffentlichen einen Fix samt Advisory, sobald er verfügbar ist.

Unterstützt wird jeweils nur der aktuelle Stand von `main` bzw. das neueste Release.

## Maßnahmen

### Kryptografie

| Bereich | Umsetzung |
|---|---|
| Daten at rest | AES-256-GCM pro Feld bzw. Datensatz. Zufälliger 96-Bit-Nonce; Associated Data bindet den Chiffretext an Tabelle und Schlüssel (z. B. `daily:2026-01-31`), Vertauschen von Datensätzen wird erkannt. |
| Schlüsselableitung | Ein 256-Bit-Master-Schlüssel, daraus per HKDF-SHA256 getrennte Schlüssel für Zugangsdaten (`secrets`), Gesundheitsdaten (`health-data`) und abgeleitete Datensatz-Kennungen (`row-ids`). Inhalte werden auf Vielfache von 256 Byte aufgefüllt, damit die Länge kurze Werte nicht verrät. |
| Schlüsselablage | Datei mit Rechten `0600` in eigenem Volume (`/keys`), atomar geschrieben, alternativ `FORMA_MASTER_KEY`. Ein Prüfwert in der Datenbank verhindert den Start mit falschem oder fehlendem Schlüssel. |
| Löschen | SQLite `secure_delete` und WAL-Checkpoint nach jeder Löschung (Schlüssel, Chat, Aufbewahrungsfrist), zusätzlich `VACUUM` bei „Gesundheitsdaten löschen“ und „Alles löschen“. Bei „Alles löschen“ wird der Master-Schlüssel ersetzt; alte Backups werden dadurch unlesbar, **sofern keine Kopie des alten Schlüssels** (z. B. im Passwortmanager) mehr existiert. Kommt der Schlüssel aus `FORMA_MASTER_KEY` oder einer schreibgeschützten Datei, muss er manuell ersetzt werden; die App weist darauf hin. |
| Passwörter | Argon2id (argon2-cffi, Standardparameter nach RFC 9106), parallele Hash-Berechnungen begrenzt (Schutz vor Speicher-DoS). |
| Transport | Ausgehend nur HTTPS mit Zertifikatsprüfung; eingehend TLS über Reverse-Proxy; HSTS mit `FORMA_COOKIE_SECURE=true`. |

### Authentifizierung und Sitzungen

- **Ein Konto.** Die Ersteinrichtung braucht einen einmaligen Setup-Code aus dem Container-Log. Wer nur das Netz, aber nicht den Host erreicht, kann kein Konto anlegen.
- **Sitzungs-Cookies**: zufällige 256-Bit-Tokens, in der DB nur als SHA-256-Hash gespeichert. `HttpOnly`, `SameSite=Strict`, bei HTTPS `Secure` mit `__Host-`-Präfix. Sitzungen enden nach Inaktivität und nach einer absoluten Dauer (die automatische Aktualisierung einer offenen Seite zählt nicht als Aktivität) und lassen sich einzeln widerrufen.
- **Passwörter**: mindestens 12 Zeichen; häufige Passwörter (Liste mit rund 8.500 Einträgen), Tastaturfolgen und einfache Abwandlungen werden abgelehnt.
- **CSRF**: Synchronizer-Token in einem Header, für *alle* API-Aufrufe, also auch GET.
- **Login-Bremse**: 5 freie Versuche pro Client (IPv6 pro /64), danach exponentiell bis 15 min. Ab 30 Fehlversuchen pro Minute oder 300 pro Tag insgesamt müssen alle unbekannten Clients warten, sodass gefälschte oder wechselnde Adressen nicht helfen. Browser, die sich schon einmal angemeldet haben, erkennt Forma an einem zufälligen Geräte-Cookie (serverseitig nur als Hash gespeichert, auch nach einem Neustart gültig; es ersetzt kein Passwort). Sie haben einen eigenen Zähler und sind von der Gesamtgrenze ausgenommen; Fremde können sie also nicht aussperren, auch nicht hinter derselben Adresse. Einschränkung: Wer sich während eines laufenden Angriffs von einem neuen Gerät oder nach dem Löschen der Cookies anmeldet, muss ebenfalls warten; das Tageslimit endet spätestens nach 24 Stunden oder mit einem Neustart. Gilt für Setup, Login, Passwortwechsel und Bestätigungen.
- **Re-Authentifizierung** vor Export und Löschung; Session-Fixation wird beim Login verhindert, Passwortwechsel beendet andere Sitzungen und entzieht anderen Geräten das Vertrauen.

### Web-Sicherheit

- Strikte **Content Security Policy** (`default-src 'self'`, keine Inline-Skripte, `frame-ancestors 'none'`). Das Frontend rendert keinen ungeprüften HTML-Code; Coach-Antworten werden als Text/Markdown-Elemente aufgebaut, nie per `innerHTML`.
- `X-Content-Type-Options`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `Cross-Origin-Opener/Resource-Policy`, `Cache-Control: no-store` für die API.
- **Host-Validierung** gegen DNS-Rebinding (`FORMA_ALLOWED_HOSTS`).
- Größenlimits für Anfragen und für alle Antworten von Garmin, Hevy und OpenRouter, Größen- und Zeitlimit für KI-Streams, keine Weiterleitungen bei externen Aufrufen, Eingabevalidierung über Pydantic.
- **Hochgeladene PDFs** (höchstens 8 MiB, nur nach Anmeldung) liest ein eigener Prozess mit hartem Speicher-, CPU- und Zeitlimit, der keine Dateien schreiben kann. Übernommen wird nur Text. Eingebettete Skripte oder Links werden nicht ausgeführt, aufbewahrte PDFs liefert der Server nur als Download aus.
- Fehlermeldungen ohne Stacktraces oder interne Details; Logs enthalten keine Gesundheitsdaten, Tokens oder Passwörter.

### Externe Dienste

| Dienst | Was übertragen wird | Schutz |
|---|---|---|
| Garmin Connect (offizielle Personal API) | API-Schlüssel (nur für den Token-Tausch), danach ein kurzlebiges Zugriffstoken; nur lesende Abrufe | Schlüssel verschlüsselt gespeichert, Zugriffstoken nur im Arbeitsspeicher (max. 24 h); kein Garmin-Passwort nötig |
| Hevy | API-Key | verschlüsselt gespeichert, nur lesende Endpunkte |
| OpenRouter → Mistral | Alter und Profil, Tageswerte der letzten 14 Tage, letzte Einheiten (Übungsnamen, Gewichte, Wiederholungen), Trainingsbelastung (4 Wochen), Kraft-Bestwerte (8 Wochen), die letzten 20 Chatnachrichten; Einschränkungen, Trainingsplan, Ernährung (Durchschnitte über 7 und 28 Tage) und gefundene Zusammenhänge (Sätze mit Durchschnittswerten aus 12 Monaten) jeweils nur mit eigener Freigabe. Auf Knopfdruck: ausgewählte Zeilen eines Laborbefunds, die Forma nicht zuordnen konnte, und eingerahmte Bildausschnitte eines Scans oder Fotos | nur nach Einwilligung; immer `data_collection: deny`; voreingestellt und abschaltbar (nur mit erneuter Einwilligung): `zdr: true` und `only: ["mistral"]` ohne Fallback; Inhalt vorab einsehbar („Geteilte Daten“) |

Es gibt keine Telemetrie, keine Analytics, keine CDNs und keine Schriftarten von Drittanbietern.

### Lieferkette und Container

- Python-Abhängigkeiten **hash-gepinnt** (`requirements.lock`, `pip --require-hashes --only-binary`), npm über `package-lock.json` mit `--ignore-scripts`.
- Basis-Images per Digest gepinnt; Dependabot für pip, npm, Docker und Actions. GitHub Actions sind auf Commit-SHAs gepinnt.
- Laufzeit-Image ohne Compiler, ohne pip, ohne Node; Benutzer `10001`, schreibgeschütztes Root-Dateisystem, `cap_drop: ALL`, `no-new-privileges`, Speicher-, CPU- und PID-Limits.
- Das veröffentlichte Image (`ghcr.io/pyzyi/forma`) baut ausschließlich die CI aus `main`, erst nachdem alle Prüfungen bestanden sind, mit dem kurzlebigen Token des Workflows. Jede Version ist zusätzlich unter `sha-<Commit>` abrufbar.
- CI: Ruff (inkl. Bandit-Regeln), mypy strict, automatisierte Tests, Bandit, pip-audit, npm audit, svelte-check, gitleaks, CodeQL, Grype-Imagescan.

## Bekannte Grenzen

- Wer Root-Zugriff auf den Host hat, kann Datenbank *und* Schlüssel lesen. Die Verschlüsselung schützt vor allem Backups, abgezogene Datenträger und Fehlkonfigurationen. Für höhere Anforderungen den Schlüssel über `FORMA_MASTER_KEY` aus einem Secret-Store einspielen und Host-Verschlüsselung nutzen.
- Der eingebaute Webserver trennt Verbindungen, die ihre Anfrage-Header nicht binnen 10 Sekunden senden, und nimmt höchstens 64 gleichzeitig an. Ein Gerät im selben Netz kann die App durch ständig neue Verbindungen trotzdem zeitweise unerreichbar machen (503); Daten sind dabei nicht gefährdet. Wer die App über das Heimnetz hinaus erreichbar macht, braucht einen Reverse-Proxy davor.
- Es gab **kein externes Audit** und keinen externen Penetrationstest, nur interne Prüfungen.
- Übungs- und Routinennamen aus Hevy können von anderen stammen (kopierte Routinen) und gehen an das KI-Modell. Ein präparierter Name könnte die Antworten des Coachs beeinflussen. Das Modell kann nichts auslösen: keine Werkzeuge, keine Links, Ausgabe nur als Text.
- Der Filter, der Namen und Adressen aus Befundzeilen heraushält, arbeitet mit Mustern und kann etwas übersehen. Deshalb zeigt Forma jede Zeile vor dem Senden an. Bei Bildausschnitten prüft Forma nicht selbst, ob ein Name darin steht; das bestätigt der Nutzer. Automatisch erkannte Laborwerte können falsch sein; vor dem Speichern mit dem Befund vergleichen.
- Die Garmin Personal API ist laut Garmin für die private, nicht-kommerzielle Nutzung gedacht; API-Schlüssel laufen nach der gewählten Laufzeit (30 Tage bis 1 Jahr) ab und müssen dann neu erstellt werden. Training Readiness und Trainingsstatus bietet diese API nicht an; Geburtsdatum, Geschlecht und Größe kommen aus dem Onboarding.
- Damit Abfragen, Sortierung und Deduplizierung funktionieren, liegen einige **Metadaten unverschlüsselt** vor: Datum der Tageswerte und Tagesverläufe; Startzeit, Quell-ID und Verknüpfung jeder Aktivität; Datum, Quelle und Quell-ID (teils mit Uhrzeit) von Körpermessungen; Datum der importierten Ernährungstage; Datum der Laborbefunde und Größe aufbewahrter PDFs; IDs der Hevy-Übungen; IDs, Anzahl und Reihenfolge der Hevy-Routinen; Änderungszeit des Trainingsplans; Namen, Quelle und Änderungszeit der gesetzten Profilfelder (nicht deren Werte); Kosten und Anzahl der KI-Anfragen pro Tag; Anzahl, Rolle und Zeitpunkte der Coach-Nachrichten sowie Datum und Modell der Briefings; welche Dienste verbunden sind; der Abgleichstatus samt letzter Fehlermeldung; die Einstellungen (z. B. Einwilligung, gewähltes Modell); das Audit-Log; Browser-Hinweis, Zeitpunkte und CSRF-Token der Sitzungen; Zeitpunkte bekannter Geräte. Auch die ungefähre Größe eines Datensatzes ist erkennbar. Alle Inhalte (Messwerte, Trainings, Profilwerte, Chat, Zugangsdaten) sind verschlüsselt.
- Für Daten, die an OpenRouter/Mistral gehen, gelten zusätzlich deren Bedingungen. Ohne Einwilligung und Schlüssel findet keine Übertragung statt.

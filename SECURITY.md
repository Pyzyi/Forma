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
| Schlüsselableitung | Ein 256-Bit-Master-Schlüssel, daraus per HKDF-SHA256 getrennte Schlüssel für Zugangsdaten (`secrets`) und Gesundheitsdaten (`health-data`). |
| Schlüsselablage | Datei mit Rechten `0600` in eigenem Volume (`/keys`), atomar geschrieben, alternativ `FORMA_MASTER_KEY`. Ein Prüfwert in der Datenbank verhindert den Start mit falschem Schlüssel. |
| Löschen | SQLite `secure_delete`, `VACUUM` und WAL-Checkpoint nach Löschungen; bei Konto-Löschung wird der Master-Schlüssel rotiert (Crypto-Shredding verbliebener Reste). |
| Passwörter | Argon2id (argon2-cffi, Standardparameter nach RFC 9106), parallele Hash-Berechnungen begrenzt (Schutz vor Speicher-DoS). |
| Transport | Ausgehend nur HTTPS mit Zertifikatsprüfung; eingehend TLS über Reverse-Proxy; HSTS mit `FORMA_COOKIE_SECURE=true`. |

### Authentifizierung und Sitzungen

- **Ein Konto.** Die Ersteinrichtung braucht einen einmaligen Setup-Code aus dem Container-Log. Wer nur das Netz, aber nicht den Host erreicht, kann kein Konto anlegen.
- **Sitzungs-Cookies**: zufällige 256-Bit-Tokens, in der DB nur als SHA-256-Hash gespeichert. `HttpOnly`, `SameSite=Strict`, bei HTTPS `Secure` mit `__Host-`-Präfix. Sitzungen enden nach Inaktivität und nach einer absoluten Dauer und lassen sich einzeln widerrufen.
- **CSRF**: Synchronizer-Token in einem Header, für *alle* API-Aufrufe, also auch GET.
- **Login-Bremse**: 5 freie Versuche pro Client (IPv6 pro /64), danach exponentiell bis 15 min. Zusätzlich gibt es eine globale Obergrenze, die den legitimen Besitzer nicht aussperrt. Gilt für Setup, Login, Passwortwechsel und Bestätigungen.
- **Re-Authentifizierung** vor Export und Löschung; Session-Fixation wird beim Login verhindert, Passwortwechsel beendet andere Sitzungen.

### Web-Sicherheit

- Strikte **Content Security Policy** (`default-src 'self'`, keine Inline-Skripte, `frame-ancestors 'none'`). Das Frontend rendert keinen ungeprüften HTML-Code; Coach-Antworten werden als Text/Markdown-Elemente aufgebaut, nie per `innerHTML`.
- `X-Content-Type-Options`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `Cross-Origin-Opener/Resource-Policy`, `Cache-Control: no-store` für die API.
- **Host-Validierung** gegen DNS-Rebinding (`FORMA_ALLOWED_HOSTS`).
- Größenlimits für Anfragen und für Antworten externer Dienste, Zeitlimits für Streams, Eingabevalidierung über Pydantic.
- Fehlermeldungen ohne Stacktraces oder interne Details; Logs enthalten keine Gesundheitsdaten, Tokens oder Passwörter.

### Externe Dienste

| Dienst | Was übertragen wird | Schutz |
|---|---|---|
| Garmin Connect | Anmeldung einmalig, dann Token | Passwort nie gespeichert, Tokens verschlüsselt |
| Hevy | API-Key | verschlüsselt gespeichert, nur lesende Endpunkte |
| OpenRouter → Mistral | aggregierte Kennzahlen, Profilangaben, Chatverlauf | nur nach Einwilligung; `zdr: true`, `data_collection: deny`, `only: ["Mistral"]`, `allow_fallbacks: false`; Inhalt vorab einsehbar („Geteilte Daten“) |

Es gibt keine Telemetrie, keine Analytics, keine CDNs und keine Schriftarten von Drittanbietern.

### Lieferkette und Container

- Python-Abhängigkeiten **hash-gepinnt** (`requirements.lock`, `pip --require-hashes --only-binary`), npm über `package-lock.json` mit `--ignore-scripts`.
- Basis-Images per Digest gepinnt; Dependabot für pip, npm, Docker und Actions. GitHub Actions sind auf Commit-SHAs gepinnt.
- Laufzeit-Image ohne Compiler, ohne pip, ohne Node; Benutzer `10001`, schreibgeschütztes Root-Dateisystem, `cap_drop: ALL`, `no-new-privileges`, Speicher-, CPU- und PID-Limits.
- CI: Ruff (inkl. Bandit-Regeln), mypy strict, rund 500 Tests, Bandit, pip-audit, npm audit, svelte-check, gitleaks, CodeQL, Grype-Imagescan.

## Bekannte Grenzen

- Wer Root-Zugriff auf den Host hat, kann Datenbank *und* Schlüssel lesen. Die Verschlüsselung schützt vor allem Backups, abgezogene Datenträger und Fehlkonfigurationen. Für höhere Anforderungen den Schlüssel über `FORMA_MASTER_KEY` aus einem Secret-Store einspielen und Host-Verschlüsselung nutzen.
- Die Garmin-Anbindung nutzt die inoffizielle Bibliothek `garminconnect`. Änderungen auf Garmin-Seite können die Synchronisation unterbrechen; die Daten bleiben davon unberührt.
- Garmin-Aktivitäts-IDs und Tagesdaten (Datum) liegen als Schlüsselspalten unverschlüsselt vor, damit Abfragen und Deduplizierung möglich sind. Inhalte sind verschlüsselt.
- Für Daten, die an OpenRouter/Mistral gehen, gelten zusätzlich deren Bedingungen. Ohne Einwilligung und Schlüssel findet keine Übertragung statt.

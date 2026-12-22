# Zuordnung zum BSI IT-Grundschutz

Diese Übersicht ordnet die Maßnahmen in Forma den einschlägigen Bausteinen des IT-Grundschutz-Kompendiums und den Technischen Richtlinien des BSI zu. Sie ersetzt keine Grundschutz-Prüfung, zeigt aber, welche Anforderungen die Anwendung selbst abdeckt (**App**) und was beim Betrieb zu tun bleibt (**Betrieb**).

## Kryptografie (CON.1, BSI TR-02102)

| Thema | Umsetzung | Verantwortung |
|---|---|---|
| Symmetrische Verschlüsselung | AES-256 im GCM-Modus, 96-Bit-Zufallsnonce (TR-02102-1 empfohlen) | App |
| Schlüsselableitung | HKDF mit SHA-256, getrennte Schlüssel pro Zweck | App |
| Passwort-Hashing | Argon2id (TR-02102-1 empfohlen) | App |
| Zufallszahlen | `secrets`/`os.urandom` (CSPRNG des Betriebssystems) | App |
| Schlüsselverwaltung | Eigene Datei mit `0600` in separatem Volume, atomares Schreiben, Prüfwert gegen falsche Schlüssel, Rotation bei Konto-Löschung | App |
| Schlüsselsicherung | Getrennte Sicherung des Schlüssels | Betrieb |
| TLS | Ausgehend mit Zertifikatsprüfung; eingehend über Reverse-Proxy nach TR-02102-2 (TLS 1.2+ mit sicheren Cipher-Suites, besser TLS 1.3) | App / Betrieb |

## Webanwendung (APP.3.1, CON.10)

| Thema | Umsetzung | Verantwortung |
|---|---|---|
| Authentisierung | Passwort ≥ 12 Zeichen mit Sperrliste häufiger Passwörter, Argon2id, Login-Bremse mit exponentieller Verzögerung | App |
| Sitzungsverwaltung | Zufallstoken (256 Bit), serverseitig gehasht, `HttpOnly`, `SameSite=Strict`, `Secure`/`__Host-`, Leerlauf- und Maximaldauer, Widerruf, Schutz vor Session-Fixation | App |
| Zugriffskontrolle | Alle API-Routen außer Status, Setup und Login verlangen eine gültige Sitzung und ein CSRF-Token | App |
| Eingabevalidierung | Pydantic-Schemas mit `extra="forbid"`, Längen- und Wertebereiche; Body-Limit 16 KiB (Laborbefunde 64 KiB, PDF 8 MiB, Bildausschnitte 10 MiB, Ernährungs-Export 3 MiB, entpackt höchstens 8 MiB); PDFs nur in einem begrenzten Prozess | App |
| Ausgabekodierung | Svelte-Escaping, kein `{@html}`, strikte CSP | App |
| Schutz vor CSRF/Clickjacking | CSRF-Header-Token, `SameSite=Strict`, `frame-ancestors 'none'`, `X-Frame-Options: DENY` | App |
| Fehlerbehandlung | Generische Fehlermeldungen ohne Interna; keine Stacktraces an Clients | App |
| Sicherheits-Header | CSP, `nosniff`, `no-referrer`, COOP/CORP, `Permissions-Policy`, HSTS optional | App |
| Ressourcenbegrenzung | Größen- und Zeitlimits für Antworten von Garmin, Hevy und OpenRouter, Begrenzung paralleler Hash-Berechnungen, KI-Rate-Limit | App |
| Schutz vor DNS-Rebinding | Host-Validierung | App / Betrieb (`FORMA_ALLOWED_HOSTS`) |

## Container (SYS.1.6)

| Thema | Umsetzung | Verantwortung |
|---|---|---|
| Vertrauenswürdige Images | Offizielle Basis-Images, per Digest gepinnt; Multi-Stage-Build ohne Compiler im Laufzeit-Image | App |
| Minimale Rechte | Benutzer `10001`, `cap_drop: ALL`, `no-new-privileges`, schreibgeschütztes Root-Dateisystem, `tmpfs` für `/tmp` | App (Compose) |
| Ressourcen | `mem_limit`, `cpus`, `pids_limit`, Log-Rotation | App (Compose) |
| Persistente Daten | Nur `/data` und `/keys` beschreibbar, Rechte `0700` | App |
| Health-Check | `/healthz` ohne Datenzugriff | App |
| Schwachstellenscan | Grype in der CI; wöchentlicher Lauf für neue CVEs | App |
| Aktualisierung | Image regelmäßig aktualisieren (`docker compose pull`) | Betrieb |

## Softwareentwicklung (CON.8) und Patchmanagement (OPS.1.1.3)

| Thema | Umsetzung |
|---|---|
| Sichere Entwicklung | Typisierung (mypy strict, TypeScript strict), Linting mit Sicherheitsregeln (Ruff `S`), Bandit, CodeQL (`security-extended`) |
| Tests | Automatisierte Tests, darunter Krypto, Auth, Normalisierung feindlicher Eingaben, Datenschutzfunktionen und Header |
| Abhängigkeiten | Hash-gepinnt; pip-audit, npm audit, Dependabot (pip, npm, Docker, Actions) |
| Geheimnisse im Repo | gitleaks in der CI; `.gitignore` und `.dockerignore` schließen Daten, Schlüssel und `.env` aus |
| CI-Härtung | Actions per Commit-SHA gepinnt, `permissions: contents: read`, `persist-credentials: false` |

## Protokollierung (OPS.1.1.5)

| Thema | Umsetzung |
|---|---|
| Sicherheitsereignisse | Audit-Log in der DB: Logins, Fehlversuche, Passwortwechsel, Sitzungswiderruf, Verbindungen, Einwilligung, Export, Löschung, Aufbewahrung |
| Datensparsamkeit | Keine Gesundheitsdaten, Tokens oder Passwörter in Logs; höchstens 1 Jahr und je Klasse begrenzt (Sicherheitsereignisse 2000, Fehlversuche 500, Routine 300), damit Routine-Einträge keine Sicherheitsereignisse verdrängen |
| Container-Logs | Rotation über `json-file` mit `max-size`/`max-file` |

## Datensicherung (CON.3) und Datenschutz (CON.2)

| Thema | Umsetzung | Verantwortung |
|---|---|---|
| Backup | SQLite-Datenbank mit verschlüsselten Inhalten. Container stoppen und das ganze Datenvolume sichern (inklusive `forma.db-wal`, falls vorhanden). Für externe Backups geeignet, **sofern der Schlüssel nicht im selben Backup liegt** | Betrieb |
| Wiederherstellung | Datenvolume und passende `master.key` zurücklegen. Start nur mit passendem Schlüssel, sonst klare Fehlermeldung | App |
| Datenschutz | Siehe [DATENSCHUTZ.md](DATENSCHUTZ.md) | App / Betrieb |

## Identitäts- und Berechtigungsmanagement (ORP.4)

Forma ist eine Einzelnutzer-Anwendung: Es gibt genau ein Konto und keine Rollen. Das Konto wird mit einem Einmal-Code aus dem Container-Log angelegt. Die Anwendung hat danach keinen Mechanismus, mit dem weitere Konten entstehen können.

# Forma

**Privates Gesundheits- und Trainings-Dashboard zum Selbsthosten**: Garmin-Gesundheitsdaten, Hevy-Krafttraining und ein optionaler KI-Coach auf Basis von Mistral. Läuft als einzelner, gehärteter Container, z. B. auf ZimaOS/CasaOS, und braucht im Betrieb rund 50 MB RAM.

- **Heute**: Erholungs-Score (HRV, Ruhepuls, Schlaf), Schlafphasen, Body Battery, Trainingsbelastung (ACWR), Schritte, Vitalwerte und ein tägliches Coach-Briefing.
- **Trends**: 7 Tage bis 1 Jahr für Erholung, HRV, Ruhepuls, Schlaf, Belastung, Gewicht, VO2max und mehr.
- **Training**: alle Einheiten aus Garmin und Hevy, ohne Doppelungen. Dazu Tonnage, harte Sätze pro Muskelgruppe, Bestleistungen und e1RM-Verlauf.
- **Coach**: Chat und Tagesbriefing über OpenRouter, nur mit Mistral-Modellen, Zero Data Retention und ausdrücklicher Einwilligung.
- **Onboarding**: Profil, Ziele, Erfahrung und Verfügbarkeit. Werte, die Garmin liefert, werden automatisch übernommen. Manuelle Werte haben immer Vorrang und lassen sich zurücksetzen.

> Forma ist kein Medizinprodukt. Die Auswertungen dienen der Trainingssteuerung, nicht der Diagnose.

## Schnellstart (ZimaOS / CasaOS / Docker)

```bash
git clone <repo-url> forma && cd forma
docker compose up -d --build
docker compose logs forma | grep Setup-Code
```

1. Öffne `http://<server-ip>:8470`.
2. Gib den **Setup-Code** aus dem Container-Log ein und lege ein Passwort an (mindestens 12 Zeichen). Nur wer Zugriff auf die Logs hat, kann das Konto anlegen.
3. Das Onboarding führt durch die Verbindungen und das Profil:
   - **Garmin Connect**: Garmin bietet keinen persönlichen API-Key. Forma meldet sich *einmalig* mit E-Mail und Passwort an (MFA wird unterstützt) und speichert danach nur die Sitzungs-Tokens, verschlüsselt. **Das Passwort wird nie gespeichert.**
   - **Hevy**: API-Key aus *Hevy → Settings → Developer* (erfordert Hevy Pro).
   - **OpenRouter** (optional, für den Coach): API-Key von openrouter.ai.

Daten liegen unter `/DATA/AppData/forma/data`, der Master-Schlüssel unter `/DATA/AppData/forma/keys`.

### Wichtig für den Betrieb

| Thema | Empfehlung |
|---|---|
| **Schlüssel sichern** | `keys/master.key` **getrennt** von `data/` sichern. Ohne den Schlüssel sind die Daten nicht wiederherstellbar. Passt der Schlüssel nicht zur Datenbank, verweigert Forma den Start, statt Daten zu überschreiben. |
| **Hostname** | `FORMA_ALLOWED_HOSTS` auf den eigenen Hostnamen setzen (Schutz gegen DNS-Rebinding). Ohne Angabe sind nur IP-Adressen, `localhost` und `.local`/`.lan`/`.home.arpa` erlaubt. |
| **HTTPS** | Für Zugriff außerhalb des Heimnetzes einen TLS-Reverse-Proxy vorschalten (z. B. Caddy, Traefik, Nginx Proxy Manager) und `FORMA_TRUSTED_PROXIES` setzen. Die App nicht ungeschützt ins Internet stellen; besser über VPN (WireGuard, Tailscale) zugreifen. |
| **Zeitzone** | `TZ` setzen (Standard `Europe/Berlin`), damit Tageswerte dem richtigen Datum zugeordnet werden. |

## Konfiguration

| Variable | Standard | Bedeutung |
|---|---|---|
| `FORMA_ALLOWED_HOSTS` | *(leer)* | Erlaubte Hostnamen, kommagetrennt |
| `FORMA_TRUSTED_PROXIES` | *(leer)* | Netze vertrauenswürdiger Reverse-Proxys (für `X-Forwarded-For`) |
| `FORMA_COOKIE_SECURE` | `auto` | `auto` setzt `Secure` bei HTTPS; `true` erzwingt es und aktiviert HSTS (nur hinter TLS-Proxy!) |
| `FORMA_SYNC_INTERVAL_MINUTES` | `120` | Abstand der automatischen Synchronisation (15–1440) |
| `FORMA_INITIAL_BACKFILL_DAYS` | `90` | Wie weit der erste Abgleich zurückreicht (7–365) |
| `FORMA_SESSION_IDLE_MINUTES` | `720` | Abmeldung nach Inaktivität |
| `FORMA_SESSION_ABSOLUTE_HOURS` | `168` | Maximale Sitzungsdauer |
| `FORMA_MASTER_KEY` | *(leer)* | Alternativ zur Schlüsseldatei: Base64-Schlüssel (32 Byte), z. B. aus einem Secret-Store |
| `FORMA_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `FORMA_DEMO` | `false` | Demo-Modus mit synthetischen Daten, ohne externe Verbindungen |
| `TZ` | `Europe/Berlin` | Zeitzone |

## Sicherheit und Datenschutz in Kürze

- **Verschlüsselung at rest**: Zugangsdaten *und* Gesundheitsdaten sind feldweise mit AES-256-GCM verschlüsselt (getrennte Schlüssel pro Zweck, gebunden an den Datensatz).
- **Ein Konto, kein Fremdzugriff**: Argon2id-Passwörter, gehashte Sitzungs-Tokens, CSRF-Schutz, Login-Bremse und Host-Validierung. Dazu eine strikte Content Security Policy ohne Inline-Skripte und keine Drittanbieter-Ressourcen (Schrift und Diagramme sind selbst gehostet).
- **Datenabfluss nur bewusst**: Externe Verbindungen gehen nur zu Garmin, Hevy und, falls eingerichtet, OpenRouter. An den Coach gehen ausschließlich aggregierte Kennzahlen, und nur nach Einwilligung nach Art. 9 DSGVO. OpenRouter wird mit `zdr`, `data_collection: deny` und `only: Mistral` aufgerufen.
- **Betroffenenrechte eingebaut**: Datenexport (JSON), Löschung der Gesundheitsdaten oder des gesamten Kontos (inkl. Schlüsselrotation), einstellbare Aufbewahrungsfrist und ein Audit-Log.
- **Gehärteter Container**: kein Root, schreibgeschütztes Dateisystem, keine Capabilities, Speicher- und CPU-Limits, hash-verifizierte Abhängigkeiten.

Details: [Sicherheitskonzept](SECURITY.md) · [Architektur und Bedrohungsmodell](docs/ARCHITEKTUR.md) · [Datenschutz (DSGVO)](docs/DATENSCHUTZ.md) · [BSI IT-Grundschutz](docs/BSI-GRUNDSCHUTZ.md) · [ISO/IEC 25010](docs/ISO-25010.md)

## Entwicklung

```bash
# Backend (Python 3.13)
cd backend
python -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements.lock
pip install pytest pytest-cov ruff mypy bandit pip-audit
FORMA_DEMO=true FORMA_DATA_DIR=./data FORMA_KEY_FILE=./keys/master.key FORMA_STATIC_DIR=../frontend/dist python -m app

# Frontend (Node 22)
cd frontend
npm ci && npm run build      # oder: npm run dev (Proxy auf :8080)
```

Prüfungen, wie sie auch die CI ausführt:

```bash
cd backend && ruff check app tests && mypy app tests && pytest && bandit -q -r app -c pyproject.toml && pip-audit --require-hashes -r requirements.lock
cd frontend && npm run check && npm audit
```

### Projektstruktur

```
backend/app/
  core/          Krypto, Authentifizierung, HTTP-Sicherheit, Rate-Limits
  db/            SQLite-Zugriff (WAL, secure_delete), verschlüsselter Store
  integrations/  Garmin, Hevy, OpenRouter (+ Fakes für Demo und Tests)
  services/      Sync, Profil-Herkunft, Analytik, Coach (Datenminimierung)
  api/           FastAPI-Routen
frontend/src/
  lib/           API-Client, Router, Design-System, Diagramme
  routes/        Heute, Trends, Training, Coach, Einstellungen, Onboarding
```

## Lizenz

[MIT](LICENSE)

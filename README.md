<p align="center">
  <img src="docs/assets/hero.webp" alt="Forma: Dashboard auf Desktop und Handy" width="100%">
</p>

<p align="center">
  <a href="https://github.com/Pyzyi/Forma/actions/workflows/ci.yml"><img src="https://github.com/Pyzyi/Forma/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="https://github.com/Pyzyi/Forma/actions/workflows/codeql.yml"><img src="https://github.com/Pyzyi/Forma/actions/workflows/codeql.yml/badge.svg?branch=main" alt="CodeQL"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/Lizenz-MIT-30d158" alt="MIT-Lizenz"></a>
  <img src="https://img.shields.io/badge/Docker-amd64%20%7C%20arm64-0a84ff" alt="Docker: amd64 und arm64">
  <img src="https://img.shields.io/badge/RAM-unter%20100%20MB-32d4c4" alt="unter 100 MB RAM">
</p>

<h1 align="center">Forma</h1>

<p align="center">
  <strong>Dein privates Gesundheits- und Trainings-Dashboard.</strong><br>
  Garmin-Gesundheitsdaten, Hevy-Krafttraining und ein optionaler KI-Coach – verschlüsselt auf deinem eigenen Server.
</p>

<p align="center">
  <a href="#installation">Installation</a> ·
  <a href="#funktionen">Funktionen</a> ·
  <a href="#sicherheit-und-datenschutz-in-kürze">Sicherheit</a> ·
  <a href="#konfiguration">Konfiguration</a> ·
  <a href="#entwicklung">Entwicklung</a>
</p>

## Funktionen

### Heute: Wie erholt bin ich?

Erholungs-Score aus HRV, Ruhepuls und Schlaf, dazu Schlafphasen, Body Battery, Trainingsbelastung (ACWR), Schritte, Vitalwerte und ein tägliches Coach-Briefing.

<img src="docs/assets/heute.webp" alt="Heute-Ansicht mit Erholungs-Score und Tagesbriefing" width="100%">

### Mein Tag: der Verlauf hinter den Zahlen

Puls, Body Battery, Schritte, Schlaf und Training auf einer Zeitachse, für heute und zurückliegende Tage. Jede Kachel öffnet eine Detailansicht für den Tag, 7 Tage, 30 Tage und 1 Jahr. Solange die App offen ist, holt sie den heutigen Tag alle 5 Minuten (einstellbar), im Hintergrund alle 15.

<img src="docs/assets/tag.webp" alt="Mein Tag: Puls und Body Battery im Verlauf" width="100%">

### Training: jede Einheit, ohne Doppelungen

Forma verknüpft Hevy-Workouts mit der passenden Garmin-Einheit: Sätze und Gewichte aus Hevy, Herzfrequenz aus Garmin. Dazu Tonnage, harte Sätze pro Muskelgruppe, Bestleistungen und e1RM-Verlauf.

<table>
  <tr>
    <td width="50%"><img src="docs/assets/training.webp" alt="Alle Einheiten aus Garmin und Hevy"></td>
    <td width="50%"><img src="docs/assets/kraft.webp" alt="Kraft-Auswertung mit Volumen, Sätzen pro Muskel und Bestleistungen"></td>
  </tr>
</table>

### Trainingsplan: Was steht als Nächstes an?

Forma holt deine Routinen aus Hevy (nur lesend) und macht daraus einen Plan: an festen Wochentagen oder in fester Reihenfolge, die sich mit einem ausgelassenen Tag einfach verschiebt. Aus deinen letzten Trainings entsteht ein Vorschlag, den du nur bestätigst oder anpasst. „Heute“ zeigt dann die nächste Einheit mit Übungen und den zuletzt bewegten Gewichten, und auf Wunsch bereitet dich der Coach gezielt darauf vor.

<img src="docs/assets/plan.webp" alt="Trainingsplan mit den nächsten Einheiten, letzten Gewichten und der Trainingswoche" width="100%">

### Körper: Maße, Ernährung und Blutwerte

Gewicht mit geglättetem Trend, Umfänge, Körperfett (je Messmethode getrennt) und Blutdruck. Was Garmin und Hevy an Gewicht, Körperfett und Umfängen kennen, übernimmt Forma automatisch, den Rest trägst du ein. Laborbefunde lädst du als PDF hoch: Forma liest digitale PDFs direkt auf deinem Server, du prüfst die Werte vor dem Speichern und siehst danach ihren Verlauf neben dem Referenzbereich deines Labors. Bei Scans und Fotos rahmst du die Tabelle ein; nur dieser Ausschnitt geht an die KI, Name und Anschrift bleiben draußen. Zwei Mistral-Modelle lesen ihn unabhängig voneinander, und Forma markiert jeden Unterschied.

Gegessene Kalorien kommen automatisch über Garmin, wenn dort MyFitnessPal verbunden ist. Eiweiß, Kohlenhydrate und Fett je Mahlzeit liest Forma aus der Export-Datei von MyFitnessPal. Daraus siehst du, was du isst und was du verbrauchst, wie viel Eiweiß pro Kilogramm es ist, und deinen tatsächlichen Kalorienbedarf aus Essen und Gewichtsverlauf, mit ehrlicher Spanne und erst, wenn genug Tage vorliegen.

<img src="docs/assets/ernaehrung.webp" alt="Ernährung mit gegessenen und verbrauchten Kalorien, Makronährstoffen und Kalorienbedarf" width="100%">

<table>
  <tr>
    <td width="50%"><img src="docs/assets/koerper.webp" alt="Körper-Übersicht mit Gewichtstrend, Bauchumfang, Körperfett und Blutdruck"></td>
    <td width="50%"><img src="docs/assets/blutwerte.webp" alt="Blutwerte mit Referenzbereich und Verlauf"></td>
  </tr>
</table>

### Trends, Zusammenhänge und Coach

**Trends** von 7 Tagen bis 1 Jahr für Erholung, HRV, Ruhepuls, Schlaf, Belastung, Gewicht, VO2max und mehr. **Zusammenhänge** zeigt, was bei dir miteinander einhergeht, zum Beispiel Schlaf und Stress oder Training und HRV. Forma prüft dafür 15 feste Fragen, rechnet Trends und Wochenrhythmus heraus und zeigt nur, was sich deutlich vom Zufall abhebt. Ein Zusammenhang ist dabei keine Ursache, und das steht auch dran.

<img src="docs/assets/zusammenhaenge.webp" alt="Zusammenhänge zwischen Schlaf, Kraft, Stress und HRV" width="100%">

Der **Coach** beantwortet Fragen zu deinen Daten über OpenRouter, voreingestellt nur mit Mistral AI und Zero Data Retention, und erst nach ausdrücklicher Einwilligung. Was er kostet, steht in den Einstellungen.

<table>
  <tr>
    <td width="50%"><img src="docs/assets/trends.webp" alt="Trends der letzten 30 Tage"></td>
    <td width="50%"><img src="docs/assets/coach.webp" alt="Chat mit dem KI-Coach"></td>
  </tr>
</table>

### Auch auf dem Handy, hell und dunkel

<img src="docs/assets/mobil.webp" alt="Mobile Ansichten: Mein Tag, Herzfrequenz, Schlaf und Coach" width="100%">

<table>
  <tr>
    <td width="50%"><img src="docs/assets/hell.webp" alt="Helles Design"></td>
    <td width="50%"><img src="docs/assets/onboarding.webp" alt="Geführtes Onboarding"></td>
  </tr>
</table>

Das **Onboarding** führt durch Verbindungen, Profil und Ziele. Werte, die Garmin liefert, werden übernommen; manuelle Werte haben immer Vorrang und lassen sich zurücksetzen.

<sub>Alle Bilder zeigen den Demo-Modus mit erfundenen Daten.</sub>

> Forma ist kein Medizinprodukt. Die Auswertungen dienen der Trainingssteuerung, nicht der Diagnose; auffällige Blutwerte gehören in ärztliche Hände. Forma steht in keiner Verbindung zu Garmin, Hevy, OpenRouter, Mistral AI oder MyFitnessPal.

## Installation

Das fertige Image (`ghcr.io/pyzyi/forma`) wird automatisch heruntergeladen, für Intel/AMD und ARM.

**ZimaOS / CasaOS (Oberfläche)**

1. Im Dashboard auf **+** und dann auf die Installation einer eigenen App (*Install a customized app*) gehen.
2. **Importieren** wählen, den Inhalt der [`docker-compose.yml`](docker-compose.yml) einfügen und installieren.
3. Den Setup-Code in den Logs des Containers `forma` ablesen.

**Terminal (ZimaOS, CasaOS, jeder Docker-Host)**

```bash
mkdir -p forma && cd forma
curl -fsSLO https://raw.githubusercontent.com/Pyzyi/Forma/main/docker-compose.yml
sudo docker compose up -d
sudo docker compose logs forma | grep Setup-Code
```

**Aktualisieren**

```bash
sudo docker compose pull && sudo docker compose up -d
```

`latest` ist immer der neueste Stand. Für eine feste Version trägst du in der `docker-compose.yml` an **beiden** Stellen `ghcr.io/pyzyi/forma:v0.6.0` statt `:latest` ein. Updates, auch Sicherheitsupdates, kommen dann erst, wenn du die Nummer änderst.

<details>
<summary>Selbst bauen statt herunterladen</summary>

```bash
git clone https://github.com/Pyzyi/Forma.git && cd Forma
sudo docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

</details>

### Erste Schritte

1. Öffne `http://<server-ip>:8470`.
2. Gib den **Setup-Code** aus dem Container-Log ein und lege ein Passwort an (mindestens 12 Zeichen). Nur wer Zugriff auf die Logs hat, kann das Konto anlegen.
3. Das Onboarding führt durch die Verbindungen und das Profil:
   - **Garmin Connect**: über Garmins offizielle **Personal API**. In Garmin Connect unter *Einstellungen → Personal API* ([direkt](https://connect.garmin.com/app/settings/personalApiToken)) einen API-Schlüssel erstellen (Laufzeit 30 Tage bis 1 Jahr) und einfügen. Forma braucht weder dein Garmin-Passwort noch deine E-Mail. Der Schlüssel wird verschlüsselt gespeichert und lässt sich bei Garmin jederzeit widerrufen; notiere dir das Ablaufdatum, denn Forma erkennt es erst etwa einen Tag vorher. Die Personal API ist laut Garmin nur für die private, nicht-kommerzielle Nutzung gedacht.
   - **Hevy**: API-Key aus *Hevy → Settings → Developer* (erfordert Hevy Pro).
   - **OpenRouter** (optional, für den Coach): API-Key von openrouter.ai.

Daten liegen unter `/DATA/AppData/forma/data`, der Master-Schlüssel bewusst getrennt davon unter `/DATA/.forma-keys`. So landen Daten und Schlüssel nie zusammen in einem AppData-Backup. Den Schlüssel separat sichern, ohne ihn sind die Daten nicht wiederherstellbar.

### Wichtig für den Betrieb

| Thema | Empfehlung |
|---|---|
| **Schlüssel sichern** | `/DATA/.forma-keys/master.key` **getrennt** von `data/` sichern, z. B. im Passwortmanager. Die Compose-Datei legt den Schlüssel deshalb außerhalb von AppData ab. Wer ihn verschiebt, darf ihn nicht ins selbe Backup wie `data/` legen. Ohne den Schlüssel sind die Daten nicht wiederherstellbar. Passt der Schlüssel nicht zur Datenbank, verweigert Forma den Start, statt Daten zu überschreiben. |
| **Backup** | Container stoppen, dann den ganzen Ordner `/DATA/AppData/forma/data` kopieren (nicht nur `forma.db`, sondern auch eine vorhandene `forma.db-wal`). Zum Wiederherstellen Ordner und passende `master.key` zurücklegen, dann starten. |
| **Hostname** | `FORMA_ALLOWED_HOSTS` auf den eigenen Hostnamen setzen (Schutz gegen DNS-Rebinding). Ohne Angabe sind nur IP-Adressen, `localhost` und `.local`/`.lan`/`.home.arpa` erlaubt. |
| **HTTPS** | Ohne Proxy läuft Forma per HTTP: Passwort und Daten gehen dann unverschlüsselt durchs Heimnetz. Besser einen TLS-Reverse-Proxy vorschalten (z. B. Caddy, Traefik, Nginx Proxy Manager), in `docker-compose.yml` den Port auf `127.0.0.1:8470:8080` beschränken bzw. nur das Proxy-Netz nutzen und `FORMA_TRUSTED_PROXIES` auf die **genaue Adresse des Proxys** (z. B. `172.18.0.5/32`) setzen, nicht auf ein ganzes Netz. Die App nicht ungeschützt ins Internet stellen; von unterwegs besser per VPN (WireGuard, Tailscale) zugreifen. |
| **Zeitzone** | `TZ` setzen (Standard `Europe/Berlin`), damit Tageswerte dem richtigen Datum zugeordnet werden. |

## Konfiguration

| Variable | Standard | Bedeutung |
|---|---|---|
| `FORMA_ALLOWED_HOSTS` | *(leer)* | Erlaubte Hostnamen, kommagetrennt |
| `FORMA_TRUSTED_PROXIES` | *(leer)* | Adresse(n) des eigenen Reverse-Proxys (für `X-Forwarded-For`), möglichst als `/32` |
| `FORMA_COOKIE_SECURE` | `auto` | `auto` setzt `Secure` bei HTTPS; `true` erzwingt es und aktiviert HSTS (nur hinter TLS-Proxy!) |
| `FORMA_SYNC_INTERVAL_MINUTES` | `120` | Abstand der vollständigen Synchronisation (15–1440). Den heutigen Tag aktualisiert Forma dazwischen häufiger, siehe *Einstellungen → Verbindungen* |
| `FORMA_INITIAL_BACKFILL_DAYS` | `90` | Wie weit der erste Abgleich zurückreicht (7–365) |
| `FORMA_SESSION_IDLE_MINUTES` | `720` | Abmeldung nach Inaktivität |
| `FORMA_SESSION_ABSOLUTE_HOURS` | `168` | Maximale Sitzungsdauer |
| `FORMA_MASTER_KEY` | *(leer)* | Alternativ zur Schlüsseldatei: Base64-Schlüssel (32 Byte), z. B. aus einem Secret-Store. Wird bei „Alles löschen“ nicht automatisch rotiert, also danach selbst ersetzen. |
| `FORMA_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `FORMA_GARMIN_REGION` | `global` | `cn` nur für Garmin-Konten in China (`connect.garmin.cn`) |
| `FORMA_DEMO` | `false` | Demo-Modus mit synthetischen Daten, ohne externe Verbindungen |
| `TZ` | `Europe/Berlin` | Zeitzone |

## Sicherheit und Datenschutz in Kürze

- **Verschlüsselung at rest**: Zugangsdaten *und* Gesundheitsdaten sind feldweise mit AES-256-GCM verschlüsselt (getrennte Schlüssel pro Zweck, gebunden an den Datensatz).
- **Ein Konto, kein Fremdzugriff**: Argon2id-Passwörter, gehashte Sitzungs-Tokens, CSRF-Schutz, Login-Bremse und Host-Validierung. Dazu eine strikte Content Security Policy ohne Inline-Skripte und keine Drittanbieter-Ressourcen (Schrift und Diagramme sind selbst gehostet).
- **Datenabfluss nur bewusst**: Externe Verbindungen gehen nur zu Garmin, Hevy und, falls eingerichtet, OpenRouter. An den Coach geht nur ein kompakter Auszug (Alter und Profil, Tageswerte der letzten 14 Tage, letzte Einheiten, Trainingsbelastung und Bestwerte, Chatverlauf), und nur nach Einwilligung nach Art. 9 DSGVO; Trainingsplan, Ernährung (nur Durchschnitte) und Zusammenhänge jeweils nur mit eigener Freigabe. Blutwerte, Umfänge und Blutdruck gehen nicht an den Coach; einzelne Zeilen eines Befunds, die Forma nicht zuordnen kann, gehen nur an die KI, wenn du sie auswählst und abschickst. Der Auszug ist in der App vollständig einsehbar. OpenRouter wird immer mit `data_collection: deny` aufgerufen; `zdr` und `only: ["mistral"]` sind voreingestellt und nur mit erneuter Einwilligung abschaltbar.
- **Betroffenenrechte eingebaut**: Datenexport (JSON), Löschung der Gesundheitsdaten oder des gesamten Kontos (inkl. Schlüsselrotation), einstellbare Aufbewahrungsfrist und ein Audit-Log.
- **Gehärteter Container**: kein Root, schreibgeschütztes Dateisystem, keine Capabilities, Speicher- und CPU-Limits, hash-verifizierte Abhängigkeiten.

Details: [Sicherheitskonzept](SECURITY.md) · [Architektur und Bedrohungsmodell](docs/ARCHITEKTUR.md) · [Datenschutz (DSGVO)](docs/DATENSCHUTZ.md) · [BSI IT-Grundschutz](docs/BSI-GRUNDSCHUTZ.md) · [ISO/IEC 25010](docs/ISO-25010.md)

## Entwicklung

```bash
# Backend (Python 3.13)
cd backend
python -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements.lock -r requirements-dev.lock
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
  services/      Sync, Profil-Herkunft, Analytik, Körper, Ernährung, Laborbefunde, Zusammenhänge, Coach (Datenminimierung)
  api/           FastAPI-Routen
frontend/src/
  lib/           API-Client, Router, Design-System, Diagramme
  routes/        Heute, Trends, Training, Körper, Coach, Einstellungen, Onboarding
```

## Lizenz

[MIT](LICENSE). Mitgelieferte Fremdkomponenten (Schrift Inter, Svelte-Laufzeit, Python-Pakete) und ihre Lizenzen: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

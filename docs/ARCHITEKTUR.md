# Architektur und Bedrohungsmodell

## Überblick

```
 Browser (Svelte-SPA, CSP-strikt)
        │  HTTPS über Reverse-Proxy  (oder HTTP im Heimnetz)
        ▼
 ┌──────────────── Container (uid 10001, read-only, cap_drop ALL) ───────────────┐
 │ uvicorn / FastAPI                                                              │
 │   Middleware: Host-Validierung → Security-Header → GZip → Body-Limit            │
 │   api/        Auth · Profil · Verbindungen · Daten · Körper · Labor · Coach …   │
 │   services/   Sync-Scheduler · Profil-Herkunft · Analytik · Labor · Coach       │
 │   integrations/ Garmin · Hevy · OpenRouter   (Fakes im Demo-/Testmodus)         │
 │   core/       AES-256-GCM/HKDF · Argon2id · Sitzungen/CSRF · Login-Bremse       │
 │   db/         SQLite (WAL, secure_delete) – Inhalte feldweise verschlüsselt     │
 └───────────────┬─────────────────────────────────────┬──────────────────────────┘
                 │ /data (DB)                          │ /keys (Master-Schlüssel)
                 ▼                                     ▼
            Volume 0700                           Volume 0700 – getrennt sichern

 Ausgehend (nur HTTPS):  personal.connectapi.garmin.com · api.hevyapp.com · openrouter.ai (→ Mistral)
```

**Bewusst schlank**: ein Prozess, keine Datenbank-Server, kein Redis, keine Worker-Container. Nur zum Lesen einer PDF startet kurz ein zweiter, begrenzter Prozess. Der Sync läuft als Hintergrund-Thread im selben Prozess. Das Frontend kommt ohne Laufzeit-Abhängigkeiten aus; Diagramme sind eigene SVG-Komponenten, die Schrift ist selbst gehostet. Im Leerlauf braucht der Container unter 100 MB RAM und fast keine CPU.

## Datenfluss

1. **Sync** (alle `FORMA_SYNC_INTERVAL_MINUTES`, beim ersten Mal `FORMA_INITIAL_BACKFILL_DAYS` rückwirkend):
   - Garmin (offizielle Personal API): Tageswerte (Schlaf, HRV, Ruhepuls, Body Battery, Stress, Schritte, SpO₂, Atmung …), VO2max-Verlauf, Aktivitäten, Gewicht und Körperzusammensetzung (Körperfett, Muskelmasse, Körperwasser, Viszeralfett), Herzfrequenzzonen (max. Puls, Laktatschwelle). Der gespeicherte API-Schlüssel wird gegen ein Zugriffstoken (max. 24 h) getauscht, das nur im Arbeitsspeicher liegt. Abgerufen wird in Blöcken von höchstens 28 Tagen; jeder Block wird einzeln gespeichert.
   - Tagesverläufe (Puls, Body Battery, HRV der Nacht) für heute und alle noch offenen Tage, neueste zuerst, 15 je Lauf, bis 365 Tage erreicht sind. Endet ein Verlauf früh, weil die Uhr noch nicht übertragen hat, wird er eine Woche lang erneut geholt.
   - Dazwischen eine **schnelle Aktualisierung** nur für heute (wenige Abrufe, neue Trainings höchstens alle 15 Minuten): alle 5 bis 60 Minuten, solange die App offen ist, sonst höchstens alle 15 Minuten. Bremst Garmin (429), pausieren die automatischen Abrufe bei Garmin 15 Minuten, bei Wiederholung doppelt so lange, bis zu 6 Stunden.
   - Schritte liefert Garmin nur als Tagessumme. Forma merkt sich die Summe bei jeder Aktualisierung und berechnet daraus die Stunden.
   - Hevy: Workouts inklusive Änderungen und Löschungen (Events-Endpunkt), Übungsvorlagen, Körpermaße, Routinen samt Ordnern (ohne Notizen). Die Routinen ersetzen den gespeicherten Stand nur, wenn die Liste vollständig ankam; schlägt ihr Abruf fehl, zählen die Workouts trotzdem.
   - Normalisierung in ein gemeinsames Format. Jedes Feld wird geprüft und begrenzt; was nicht passt, wird verworfen.
2. **Deduplizierung**: Ein Hevy-Workout, das sich zeitlich mit einer Garmin-Krafteinheit überschneidet, wird mit ihr verknüpft. Angezeigt wird eine Einheit mit den Satzdaten aus Hevy und der Herzfrequenz aus Garmin.
3. **Profil-Herkunft**: Jeder Profilwert hat eine Quelle (`sync:garmin`, `sync:hevy`, `manual`). Manuelle Werte haben Vorrang; „Zurücksetzen“ stellt den synchronisierten Wert wieder her. Bei Gewicht und Körperfett gewinnt die jeweils jüngste Messung; eine spätere eigene Messung unter „Körper“ löst auch einen älteren manuellen Profilwert ab.
4. **Analytik** wird bei Abruf aus den entschlüsselten Daten berechnet; es gibt keine zweite, unverschlüsselte Kopie.
5. **Trainingsplan**: Hevy kennt keinen Zeitplan, deshalb liegt er in Forma (feste Wochentage oder feste Reihenfolge). Gespeichert ist nur der Plan selbst; was als Nächstes dran ist, ergibt sich bei jedem Abruf aus den Workouts. Ein Workout gehört zu der Routine, die Hevy nennt, sonst entscheiden Titel und Übungen.
6. **Coach**: Aus den Daten wird ein kompakter Kontext gebaut (Profil, 14 Tage Kennzahlen, letzte Einheiten, Belastung, Bestwerte, bei jeweils eigener Freigabe Trainingsplan, Ernährungs-Durchschnitte und Zusammenhänge). Er geht nur nach Einwilligung an OpenRouter und ist in der App unter „Geteilte Daten“ vorab einsehbar.
7. **Körper**: Messungen aus Garmin, Hevy und eigener Eingabe werden pro Tag zusammengeführt. Der Gewichtstrend ist ein zeitgewichteter Mittelwert; Körperfett bleibt nach Messmethode getrennt, weil sich Methoden nicht vergleichen lassen.
8. **Laborbefunde**: Die PDF liest ein eigener Prozess (`pdf_worker.py`) und liefert nur Textzeilen zurück. Daraus erkennt Forma Name, Ergebnis, Einheit und Referenzbereich; Unsicheres wird markiert. Bei Scans liefert der Prozess die Seitenbilder an den Browser; den gewählten Ausschnitt schreiben zwei Mistral-Modelle ab, derselbe Parser wertet beide Abschriften aus, und jede Abweichung wird markiert. Gespeichert wird erst nach der Prüfung durch den Nutzer. Werte in verschiedenen Einheiten bilden getrennte Verläufe, umgerechnet wird nichts.
9. **Ernährung**: Garmin liefert die Tageskalorien, der MyFitnessPal-Export (CSV oder ZIP) die Makronährstoffe je Mahlzeit; gibt es beides, zählt der Import. Der heutige Tag wird nicht übernommen, er ist noch nicht fertig. Ein neuer Import ersetzt alle Tage seines Zeitraums; sind Zeilen unlesbar, nur die lesbaren Tage. Notizen und übrige Spalten werden nicht gespeichert. Tage unter 50 % oder über 250 % des eigenen Medians (45 Tage davor und danach) bleiben sichtbar, zählen aber nicht in Durchschnitte. Der Kalorienbedarf ist die mittlere Aufnahme minus der Gewichtsänderung (Regression über 28 Tage, 7700 kcal/kg) und erscheint erst ab 14 protokollierten Tagen und 6 Wägungen über mindestens 18 Tage. Es zählen nur Wägungen aus der protokollierten Zeit. Die Spanne berücksichtigt, dass Wasser im Körper von Tag zu Tag nachwirkt, und fehlende Tage. Nach einer deutlichen Umstellung (über 400 kcal) bleibt der Wert aus, bis sich das Gewicht beruhigt hat.
10. **Zusammenhänge**: 15 feste Fragen über 365 Tage, keine freie Suche. Jeder Wert wird als Abweichung vom Üblichen der umliegenden 15 Tage und vom eigenen Mittel desselben Wochentags (6 Wochen davor und danach) betrachtet, danach Rangkorrelation. Die Signifikanz berücksichtigt, dass Nachbartage einander ähneln, und wird für die Zahl der Fragen korrigiert (Benjamini-Hochberg, 5 %). Gezeigt wird ab |r| = 0,15 und mindestens 45 Tagen (30 bei Kraft). Stress ist der Anteil der wachen Zeit mit mittlerem oder hohem Stress, nicht Garmins Tagesmittel, das auch die Nacht enthalten kann. Tage mit Training ohne Belastungswert zählen nicht als Ruhetage. In Simulationen ohne echten Zusammenhang und mit festem Wochenrhythmus erschien bei 0 bis 5 % der Nutzer irgendeine Meldung. Was viele Werte zugleich trifft, etwa Wechselschicht oder häufige Infekte, erscheint dagegen als Zusammenhang; die App weist darauf hin. Ein Zusammenhang belegt keine Ursache. Gespeichert wird nichts; Blutwerte und Umfänge bleiben außen vor, weil wenige Messungen im Jahr dafür nicht reichen.

## Vertrauensgrenzen

| Grenze | Annahme | Kontrolle |
|---|---|---|
| Browser ↔ Server | Netz kann mitlesen (WLAN, fremde Geräte) | TLS-Proxy empfohlen, `Secure`-Cookies, HSTS optional |
| Server ↔ Garmin/Hevy/OpenRouter | Gegenstelle kann fehlerhafte oder feindliche Daten liefern | Zertifikatsprüfung, Größen- und Zeitlimits, strikte Normalisierung |
| Hochgeladene PDF ↔ Server | Datei kann beschädigt oder bösartig sein | Eigener Prozess ohne Dateizugriff zum Schreiben, mit Speicher-, CPU- und Zeitlimit; nur Text wird übernommen; aufbewahrte PDFs nur als Download |
| Container ↔ Host | Host-Admin ist vertrauenswürdig | Least Privilege im Container; Schlüssel getrennt vom Datenvolume |
| Coach-Ausgabe ↔ Browser | Modellantwort ist nicht vertrauenswürdig | Rendering ohne HTML, nur Text/Markdown-Elemente; Längenbegrenzung |

## Bedrohungsmodell (STRIDE)

| Bedrohung | Szenario | Gegenmaßnahme |
|---|---|---|
| **S**poofing | Jemand im LAN legt vor dem Besitzer ein Konto an | Setup-Code nur im Container-Log; Code-Versuche gebremst |
| | Passwort-Raten | Argon2id, Login-Bremse pro Client und global (auch gegen gefälschte `X-Forwarded-For`-Adressen), kein Benutzername zu erraten |
| | Gestohlener Garmin-Schlüssel | Kein Garmin-Passwort in Forma; Schlüssel verschlüsselt, befristet und bei Garmin widerrufbar; Zugriffstoken nur im Arbeitsspeicher |
| | Session-Diebstahl über XSS | `HttpOnly`-Cookie, strikte CSP, kein `{@html}` |
| **T**ampering | CSRF von einer fremden Seite | `SameSite=Strict` und CSRF-Header für alle API-Aufrufe |
| | Manipulation der DB-Datei | AES-GCM mit Associated Data: veränderte oder vertauschte Datensätze fallen beim Entschlüsseln auf |
| | Lieferkette (manipulierte Pakete) | Hash-gepinnte Wheels, Digest-gepinnte Images, SHA-gepinnte Actions, Dependabot |
| **R**epudiation | Unklar, wer Daten exportiert oder gelöscht hat | Audit-Log (Login, Export, Löschung, Verbindungen, Einwilligung) ohne Gesundheitsdaten |
| **I**nformation disclosure | Backup oder Datenträger gelangt in fremde Hände | Inhalte verschlüsselt, Schlüssel separat |
| | DNS-Rebinding aus dem Browser | Host-Validierung |
| | Abfluss an KI-Anbieter | Opt-in, Datenminimierung, `data_collection: deny`; ZDR und „nur Mistral“ voreingestellt, Lockerung nur mit neuer Einwilligung |
| | Logs enthalten sensible Daten | Keine Bodies, Tokens oder Gesundheitswerte in Logs; Drittbibliotheken leise gestellt |
| **D**enial of service | Große Anfragen oder Antworten | 16-KiB-Body-Limit (Laborbefunde 64 KiB, PDF 8 MiB, Bildausschnitte 10 MiB, Ernährungs-Export 3 MiB gepackt und 8 MiB entpackt) mit 15 s Lesezeit, 10 s Zeitlimit für Anfrage-Header, Antwortlimits (Garmin 8 MiB, Hevy 4 MiB, OpenRouter 2 MiB, Stream 512 KiB/180 s), begrenzte Seitenzahl beim Abruf |
| | PDF-Bombe, viele Uploads | 8 MiB Dateigröße, eine PDF zur Zeit, höchstens 200 MB aufbewahrte PDFs, Lesen im eigenen Prozess mit 224 MiB Speicher und 20 s CPU-Zeit |
| | Argon2-Speicherverbrauch durch parallele Logins | max. 2 parallele Hash-Berechnungen, danach 503 |
| | Ressourcenhunger auf dem NAS | Container-Limits für RAM, CPU und PIDs |
| **E**levation of privilege | Ausbruch aus der Anwendung | Nicht-Root, read-only, keine Capabilities, `no-new-privileges`, kein Shell-Aufruf im Code |

## Wichtige Entscheidungen

- **SQLite statt Postgres**: ein Nutzer, wenige Megabyte Daten (mehr nur bei aufbewahrten PDFs), kein zusätzlicher Dienst und keine zusätzliche Angriffsfläche.
- **Feldweise Verschlüsselung statt SQLCipher**: keine native Sonderbibliothek, Schlüssel pro Zweck, Datensatzbindung über AAD.
- **Svelte ohne UI-Bibliothek**: kleines Bundle (rund 110 kB gzip samt CSS), volle Kontrolle über das Design, CSP-kompatibel.
- **Kein eigener KI-Server**: Mistral über OpenRouter mit ZDR. Lokale Modelle bräuchten auf einem NAS ein Vielfaches an RAM und CPU.

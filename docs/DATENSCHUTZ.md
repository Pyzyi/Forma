# Datenschutz (DSGVO)

Forma ist für den **privaten Eigenbetrieb** gedacht: eine Person hostet die App für sich selbst. In diesem Fall greift meist die Haushaltsausnahme (Art. 2 Abs. 2 lit. c DSGVO). Die App ist trotzdem so gebaut, dass sie die Grundsätze der DSGVO technisch umsetzt. Das ist wichtig, sobald Forma für andere Personen betrieben wird oder Daten an Dritte (OpenRouter/Mistral) gehen.

Dieses Dokument ist keine Rechtsberatung.

## Verarbeitete Daten

| Kategorie | Beispiele | Quelle | Art. 9? |
|---|---|---|---|
| Kontodaten | Passwort-Hash, Sitzungen und bekannte Geräte (gehasht), Audit-Log | Nutzer, System | nein |
| Zugangsdaten | Garmin-API-Schlüssel, Hevy-API-Key, OpenRouter-API-Key | Nutzer | nein |
| Profil | Geburtsdatum, Geschlecht, Größe, Gewicht, Ziele, Erfahrung, Einschränkungen | Nutzer, Garmin, Hevy | teilweise (Gesundheit) |
| Gesundheitswerte | Schlaf, HRV, Ruhepuls, Body Battery, Stress, SpO₂, Atmung, VO2max; Tagesverläufe von Puls, HRV, Body Battery und Schritten | Garmin | **ja** |
| Training | Aktivitäten, Herzfrequenz, Sätze, Gewichte, Wiederholungen; Routinen (ohne Notizen) und Trainingsplan | Garmin, Hevy | **ja** |
| Körper | Gewicht, Körperfett, Umfänge, Blutdruck, Notizen | Garmin, Hevy, Nutzer | **ja** |
| Ernährung | Kalorien je Tag; aus dem Import Kalorien, Eiweiß, Kohlenhydrate, Fett, Ballaststoffe und Zucker je Mahlzeit samt Mahlzeitenname, keine Lebensmittel, keine Notizen | Garmin, Nutzer (MyFitnessPal-Export) | **ja** |
| Laborbefunde | Datum, Laborwerte, Einheiten, Referenzbereiche, Notiz; die PDF nur auf ausdrücklichen Wunsch | Nutzer | **ja** |
| Coach | Chatverlauf, Tagesbriefings | Nutzer, Mistral | **ja** |
| KI-Kosten | Anzahl und Kosten der Anfragen pro Tag (bleiben bei „Gesundheitsdaten löschen“ erhalten) | OpenRouter | nein |

Es werden **keine** Standortspuren (GPS-Tracks) gespeichert. Es gibt keine Telemetrie, kein Tracking und keine Cookies außer zwei technisch nötigen: dem Sitzungs-Cookie und einem Geräte-Cookie (Zufallswert, höchstens 400 Tage), das bekannte Geräte von der globalen Login-Sperre ausnimmt.

## Grundsätze nach Art. 5 und Art. 25 DSGVO

| Grundsatz | Umsetzung |
|---|---|
| Rechtmäßigkeit und Transparenz | Onboarding erklärt jede Verbindung; „Geteilte Daten“ zeigt den Datenblock für die KI, auch schon vor der Einwilligung. |
| Zweckbindung | Daten dienen nur der Anzeige und Auswertung für die nutzende Person; keine Weitergabe außer an den gewählten KI-Dienst. |
| Datenminimierung | Kein GPS, keine Rohdaten-Streams. An den Coach geht ein begrenzter Auszug: Alter (nicht das Geburtsdatum), Körper- und Trainingsprofil, Tageswerte der letzten 14 Tage (Schlaf, HRV, Ruhepuls, Body Battery, Stress, Schritte, Erholung), bis zu 12 Einheiten mit Übungsnamen, Gewichten, Wiederholungen, RPE, Distanz und Herzfrequenz, die Trainingsbelastung der letzten 4 Wochen, die Sätze pro Muskelgruppe, die sechs besten Kraftwerte der letzten 8 Wochen und die letzten 20 Chatnachrichten. Übungsnamen können selbst vergebene Freitexte aus Hevy sein. Der Trainingsplan (Routinennamen, geplante Übungen und Sätze, zuletzt bewegte Gewichte) geht nur mit eigener Freigabe mit; wer schon vor Version 0.3.0 eingewilligt hat, wird einmal danach gefragt. Nach dem Widerruf dieser Freigabe gehen auch frühere Chatnachrichten nicht mehr mit, weil sie den Plan enthalten können. Die Ernährung geht ebenfalls nur mit eigener Freigabe mit, und nur als Durchschnitt über 7 und 28 Tage samt errechnetem Kalorienbedarf, nie einzelne Tage oder Mahlzeiten; für den Widerruf gilt dasselbe. Gefundene Zusammenhänge gehen auch nur mit eigener Freigabe mit, als fertige Sätze mit Durchschnittswerten; betrifft einer die Ernährung, braucht er zusätzlich deren Freigabe. Notizen aus Routinen speichert Forma nicht. Tagesverläufe, Blutwerte, Umfänge und Blutdruck gehen nie an den Coach. Einschränkungen und Verletzungen werden nur mit gesonderter Freigabe geteilt. |
| Richtigkeit | Manuelle Korrekturen haben Vorrang vor synchronisierten Werten und lassen sich zurücksetzen. |
| Speicherbegrenzung | Aufbewahrungsfrist einstellbar (1, 2 oder 5 Jahre, oder unbegrenzt; Standard 2 Jahre). Ältere Daten werden automatisch gelöscht. Tagesverläufe bleiben höchstens 365 Tage, auch wenn die Frist länger ist. Selbst eingetragene Messungen, importierte Ernährungsdaten und Laborbefunde sind ausgenommen: Sie lassen sich nicht erneut abrufen und bleiben, bis man sie löscht. |
| Integrität und Vertraulichkeit | AES-256-GCM für Inhalte, Argon2id, gehärteter Container; siehe [SECURITY.md](../SECURITY.md). |
| Privacy by Default | Coach ist aus, bis Schlüssel *und* Einwilligung vorliegen; ZDR und „nur Mistral“ sind voreingestellt. |

## Einwilligung für den KI-Coach (Art. 9 Abs. 2 lit. a)

- Die Einwilligung wird im Onboarding oder in *Einstellungen → KI-Coach* aktiv erteilt, mit Datum gespeichert und im Audit-Log festgehalten.
- Ein Widerruf ist jederzeit mit einem Klick möglich. Danach wird nichts mehr übertragen.
- Ohne Einwilligung lehnt der Server jeden Aufruf ab, der Daten an die KI sendet (Chat, Briefing, Zuordnung von Befundzeilen und Lesen von Bildausschnitten), nicht nur die Oberfläche.
- Die Einwilligung gilt für die angezeigten Empfänger. Wer „Nur Mistral AI“ oder Zero Data Retention abschaltet, muss neu einwilligen; sonst wird der Coach deaktiviert.
- Die Einwilligung ist freiwillig: Das Onboarding lässt sich auch mit hinterlegtem Schlüssel ohne sie abschließen.

## Laborbefunde

- Eine hochgeladene PDF wird auf dem eigenen Server gelesen und danach verworfen. Gespeichert werden erst die Werte, die man geprüft und bestätigt hat; die PDF selbst nur, wenn man das einschaltet (dann verschlüsselt).
- Name, Geburtsdatum, Anschrift und Ähnliches aus dem Befund übernimmt Forma nicht. Eine aufbewahrte PDF enthält sie natürlich weiterhin.
- Zeilen, die Forma nicht sicher zuordnen kann, zeigt die App an. Wer den KI-Coach eingerichtet hat, kann sie der KI zur Zuordnung schicken. Das ist eine eigene Einwilligung für diesen einen Vorgang: Übertragen werden nur die angehakten, sichtbaren Zeilen, an dieselben Empfänger und unter denselben Bedingungen wie beim Coach. Zeilen mit Namen, Adressen, Datums- oder Auftragsangaben sortiert Forma vorher aus; das ist eine Hilfe, keine Garantie, deshalb vor dem Absenden kurz hinsehen. Der Server prüft das noch einmal und hält nur die Anzahl der Zeilen im Audit-Log fest.
- Fotos und gescannte Seiten öffnet der Browser. Der Nutzer rahmt die Tabelle ein, bestätigt, dass weder Name noch Geburtsdatum oder Anschrift darin stehen, und schickt nur diesen Ausschnitt an die KI. Ort, Zeit und Gerät aus der Bilddatei entfernen Browser und Server. Forma nutzt dafür bewusst nicht die OCR-Funktion von OpenRouter, weil „Zero Data Retention“ dort nicht gilt, sondern Mistral-Modelle, die Bilder direkt lesen. Forma speichert weder Foto noch Ausschnitt; eine gescannte PDF nur auf Wunsch.
- Forma vergleicht nur mit dem Referenzbereich des Labors und stellt keine Diagnosen.

## Empfänger und Drittlandtransfer

| Empfänger | Zweck | Hinweis |
|---|---|---|
| Garmin | Abruf der eigenen Daten über die offizielle Personal API | Daten liegen dort ohnehin; Forma liest nur. Der Schlüssel lässt sich in Garmin Connect jederzeit widerrufen. Ob Garmin-Daten an den optionalen KI-Coach gehen, entscheidet allein die Einwilligung in Forma. |
| Hevy | Abruf der eigenen Workouts und Routinen | Nur lesende API-Aufrufe. |
| OpenRouter (USA) → Mistral AI (EU) | KI-Coach; auf Wunsch einzelne Zeilen oder Bildausschnitte eines Laborbefunds | Voreingestellt leitet OpenRouter nur an Mistral weiter (`only`, `allow_fallbacks: false`) und nur an Endpunkte mit Zero Data Retention (`zdr`); beides lässt sich in den Einstellungen abschalten, dann können andere Hosting-Anbieter die Daten erhalten bzw. vorübergehend speichern. Eine Trainingsnutzung ist immer ausgeschlossen (`data_collection: deny`). Für OpenRouter als US-Anbieter gelten dessen Bedingungen bzw. das EU-US Data Privacy Framework, soweit zertifiziert. Wer das vermeiden will, nutzt den Coach nicht; alle anderen Funktionen arbeiten vollständig lokal. |

## Betroffenenrechte

| Recht | In Forma |
|---|---|
| Auskunft, Art. 15 / Datenübertragbarkeit, Art. 20 | *Einstellungen → Datenschutz → Export*: maschinenlesbarer JSON-Export aller gespeicherten personenbezogenen Daten (nach erneuter Passworteingabe). Nicht enthalten sind Passwort-Hash, Tokens und API-Schlüssel. Aufbewahrte Befund-PDFs lädt man einzeln unter *Körper → Blutwerte* herunter. |
| Berichtigung, Art. 16 | Profil jederzeit änderbar; manuelle Werte überschreiben synchronisierte. Eigene Messungen und Befunde lassen sich einzeln ändern und löschen. |
| Löschung, Art. 17 | „Gesundheitsdaten löschen“ (Messwerte, Körpermessungen, Ernährung, Laborbefunde samt PDFs, Trainings, Routinen, Trainingsplan, Coach-Verlauf sowie die gesundheitsbezogenen Profilfelder wie Gewicht, Körperfett, VO2max, Herzfrequenzwerte, Zielgewicht und Einschränkungen; Konto, Verbindungen und Präferenzen bleiben) oder „Alles löschen“ (inklusive Konto und Zugangsdaten, mit Schlüsselrotation). Beides erfordert Passwort und Bestätigungswort. Solange Garmin oder Hevy verbunden sind, lädt der nächste Abgleich Daten erneut; vorher trennen, wenn das nicht gewünscht ist. Nach „Alles löschen“ auch Backups und gesicherte Kopien des Master-Schlüssels löschen. |
| Widerruf, Art. 7 Abs. 3 | Einwilligung für den Coach jederzeit widerrufbar, die Freigaben für Trainingsplan, Ernährung und Zusammenhänge auch einzeln. |
| Einschränkung, Art. 18 / Widerspruch, Art. 21 | Verbindungen lassen sich einzeln trennen; danach werden keine Daten mehr abgerufen (ein gerade laufender Abgleich wird noch beendet). |

Hinweis: Löschen in Forma entfernt die Daten *aus Forma*. Die Daten bei Garmin und Hevy bleiben davon unberührt und werden dort verwaltet.

## Technische und organisatorische Maßnahmen (Art. 32)

Siehe [SECURITY.md](../SECURITY.md) und [BSI-GRUNDSCHUTZ.md](BSI-GRUNDSCHUTZ.md). Für den Betrieb empfohlen:

1. Zugriff nur aus dem Heimnetz oder per VPN; sonst TLS-Reverse-Proxy.
2. Verschlüsselte Backups von `data/` (`/DATA/AppData/forma/data`); dafür den Container stoppen und den ganzen Ordner kopieren (nicht nur `forma.db`); den Schlüssel (`/DATA/.forma-keys`) getrennt aufbewahren, z. B. im Passwortmanager.
3. Regelmäßige Updates des Containers (`docker compose pull`).
4. Host-Festplattenverschlüsselung, wenn das Gerät physisch zugänglich ist.

## Datenschutz-Folgenabschätzung (Art. 35)

Für den rein privaten Einsatz nicht erforderlich. Wird Forma für andere Personen betrieben (Verein, Coaching), ist wegen der Gesundheitsdaten in der Regel eine DSFA nötig. Das Bedrohungsmodell in [ARCHITEKTUR.md](ARCHITEKTUR.md) kann dafür als Grundlage dienen. Forma ist allerdings als Einzelnutzer-Anwendung konzipiert.

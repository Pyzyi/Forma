/**
 * What the AI coach transmits – one wording for onboarding, settings and the
 * coach page. Keep in step with `backend/app/services/coach.py`.
 */
export const SHARED_DATA =
  "Alter, Geschlecht, Größe, Gewicht, Körperfett, VO2max, Herzfrequenzgrenzen, Trainingsprofil und Ziele; " +
  "Tageswerte der letzten 14 Tage (Schlaf, HRV, Ruhepuls, Body Battery, Stress, Schritte, Erholung); " +
  "bis zu 12 einzelne Einheiten mit Datum, Übungen, Gewichten, Distanz und Herzfrequenz; " +
  "Trainingsbelastung der letzten 4 Wochen, Sätze pro Muskelgruppe; Kraft-Bestwerte der letzten 8 Wochen; die letzten 20 Chatnachrichten; " +
  "Einschränkungen nur bei gesonderter Freigabe";

/** Sent only with its own permission (`ai_share_plan`). */
export const PLAN_DATA = "dein Trainingsplan mit Routinennamen, geplanten Übungen, Sätzen und den zuletzt bewegten Gewichten";

/** Sent only with its own permission (`ai_share_nutrition`). */
export const NUTRITION_DATA =
  "deine Ernährung als Durchschnitt der letzten 7 und 28 Tage: Kalorien, Abstand zum Verbrauch, Eiweiß, Kohlenhydrate, Fett, Eiweiß pro Kilogramm und der errechnete Kalorienbedarf, keine einzelnen Tage oder Mahlzeiten";

/** Sent only with its own permission (`ai_share_insights`). */
export const INSIGHT_DATA =
  "gefundene Zusammenhänge aus den letzten 12 Monaten als fertige Sätze mit Durchschnittswerten (zu Schlaf, HRV, Ruhepuls, Stress, Schritten, Training und Kraft, zur Ernährung nur, wenn sie ebenfalls freigegeben ist)";

export const NOT_SHARED =
  "Nicht übermittelt werden dein Name, Geburtsdatum, Geräte- oder Konto-Kennungen und GPS-Daten, ebenso wenig Blutwerte, Umfänge und Blutdruck; einzelne Befundzeilen oder Bildausschnitte gehen nur an die KI, wenn du sie selbst auswählst und abschickst. " +
  "Selbst vergebene Übungs- und Routinennamen aus Hevy gehen unverändert mit; Notizen aus Routinen speichert Forma gar nicht erst.";

/** Who receives the data under the given privacy settings, and what they may keep. */
export function recipients(onlyMistral: boolean, zdr: boolean): string {
  return (
    `OpenRouter (USA) und ${onlyMistral ? "Mistral AI" : "wechselnde Hosting-Anbieter des gewählten Modells"}` +
    (zdr ? " (ohne Speicherung der Anfragen)" : " (Anfragen können dort gespeichert werden)")
  );
}

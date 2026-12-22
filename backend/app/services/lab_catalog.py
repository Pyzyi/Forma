"""Known laboratory markers and units.

The catalogue only names and groups values. It deliberately contains no
reference ranges: those depend on the laboratory, method, age and sex and are
always taken from the user's own report.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

GROUPS: dict[str, str] = {
    "blood": "Blutbild",
    "lipids": "Blutfette",
    "sugar": "Zucker",
    "nutrients": "Vitamine und Mineralstoffe",
    "hormones": "Hormone",
    "thyroid": "Schilddrüse",
    "liver": "Leber und Muskel",
    "kidney": "Niere und Stoffwechsel",
    "inflammation": "Entzündung",
    "other": "Weitere Werte",
}


@dataclass(frozen=True)
class Marker:
    label: str
    group: str
    about: str  # one neutral sentence, no interpretation
    aliases: tuple[str, ...] = ()


MARKERS: dict[str, Marker] = {
    # Blutbild
    "hemoglobin": Marker("Hämoglobin", "blood", "Roter Blutfarbstoff, transportiert Sauerstoff.", ("Hb", "Haemoglobin")),
    "hematocrit": Marker("Hämatokrit", "blood", "Anteil der Blutzellen am Blutvolumen.", ("Hkt", "Hk", "Haematokrit")),
    "erythrocytes": Marker("Erythrozyten", "blood", "Rote Blutkörperchen.", ("Ery", "Erys", "RBC")),
    "leukocytes": Marker("Leukozyten", "blood", "Weiße Blutkörperchen, Teil der Immunabwehr.", ("Leuko", "Leukos", "WBC")),
    "platelets": Marker("Thrombozyten", "blood", "Blutplättchen, wichtig für die Gerinnung.", ("Thrombo", "Thrombos", "PLT")),
    "mcv": Marker("MCV", "blood", "Mittleres Volumen der roten Blutkörperchen."),
    "mch": Marker("MCH", "blood", "Mittlerer Hämoglobingehalt je rotem Blutkörperchen.", ("HbE",)),
    "mchc": Marker("MCHC", "blood", "Mittlere Hämoglobinkonzentration der roten Blutkörperchen."),
    "rdw": Marker(
        "RDW",
        "blood",
        "Größenverteilung der roten Blutkörperchen.",
        ("RDW-CV", "EVB", "Ery-Verteilungsbreite", "Erythrozyten-Verteilungsbreite"),
    ),
    "neutrophils": Marker(
        "Neutrophile", "blood", "Untergruppe der weißen Blutkörperchen.", ("Neutrophile Granulozyten", "Neutrophile abs.")
    ),
    "lymphocytes": Marker("Lymphozyten", "blood", "Untergruppe der weißen Blutkörperchen.", ("Lymphozyten abs.", "Lympho")),
    "monocytes": Marker("Monozyten", "blood", "Untergruppe der weißen Blutkörperchen.", ("Monozyten abs.", "Mono")),
    "eosinophils": Marker(
        "Eosinophile", "blood", "Untergruppe der weißen Blutkörperchen.", ("Eosinophile Granulozyten", "Eosinophile abs.", "Eos")
    ),
    "basophils": Marker(
        "Basophile", "blood", "Untergruppe der weißen Blutkörperchen.", ("Basophile Granulozyten", "Basophile abs.", "Baso")
    ),
    # Blutfette
    "cholesterol": Marker(
        "Gesamtcholesterin",
        "lipids",
        "Summe der Cholesterinanteile im Blut.",
        ("Cholesterin", "Cholesterin gesamt", "Cholesterin, gesamt", "Chol"),
    ),
    "ldl": Marker(
        "LDL-Cholesterin",
        "lipids",
        "Bringt Cholesterin zu den Zellen.",
        ("LDL", "Cholesterin LDL", "LDL-Chol", "LDL-Cholesterin direkt", "LDL-C", "LDL-Cholesterin berechnet"),
    ),
    "hdl": Marker("HDL-Cholesterin", "lipids", "Bringt Cholesterin zurück zur Leber.", ("HDL", "Cholesterin HDL", "HDL-Chol", "HDL-C")),
    "non_hdl": Marker("Non-HDL-Cholesterin", "lipids", "Gesamtcholesterin ohne HDL.", ("Non-HDL", "Cholesterin non-HDL", "nonHDL-Chol")),
    "triglycerides": Marker(
        "Triglyzeride",
        "lipids",
        "Nahrungsfette im Blut, schwanken mit der letzten Mahlzeit.",
        ("Triglyceride", "Trigl", "TG", "Neutralfette"),
    ),
    "lpa": Marker(
        "Lipoprotein (a)", "lipids", "Überwiegend erblich festgelegter Blutfettwert.", ("Lp(a)", "Lipoprotein a", "Lipoprotein(a)")
    ),
    "apob": Marker("Apolipoprotein B", "lipids", "Eiweiß auf LDL und verwandten Partikeln.", ("ApoB", "Apo B")),
    # Zucker
    "glucose": Marker(
        "Glukose",
        "sugar",
        "Blutzucker im Moment der Abnahme.",
        ("Glucose", "Blutzucker", "Glukose nüchtern", "Glucose nüchtern", "Nüchternglukose", "BZ", "Glucose i. Fluorid"),
    ),
    "hba1c": Marker(
        "HbA1c",
        "sugar",
        "Langzeitzucker, spiegelt etwa die letzten 8 bis 12 Wochen.",
        ("Hb A1c", "Hämoglobin A1c", "HbA1c (NGSP)", "HbA1c (IFCC)", "HbA1c IFCC", "HbA1c NGSP", "Glykohämoglobin"),
    ),
    "insulin": Marker("Insulin", "sugar", "Hormon, das Zucker in die Zellen bringt.", ("Insulin nüchtern",)),
    # Vitamine und Mineralstoffe
    "vitamin_d": Marker(
        "Vitamin D (25-OH)",
        "nutrients",
        "Speicherform von Vitamin D, schwankt mit der Jahreszeit.",
        (
            "Vitamin D",
            "Vitamin D (25-Hydroxy)",
            "25-OH-Vitamin D",
            "25-OH-Vitamin D3",
            "25-Hydroxy-Vitamin D",
            "Vitamin D3 (25-OH)",
            "Vitamin D 25-OH",
            "Vitamin D3",
            "Vitamin D3 25-OH",
            "25-OH-Vit. D",
            "25(OH)D",
            "Calcidiol",
        ),
    ),
    "vitamin_b12": Marker("Vitamin B12", "nutrients", "Wichtig für Blutbildung und Nerven.", ("Vit. B12", "Vit B12", "B12", "Cobalamin")),
    "holo_tc": Marker(
        "Holo-Transcobalamin",
        "nutrients",
        "Der für Zellen nutzbare Anteil von Vitamin B12.",
        ("Holo-TC", "HoloTC", "aktives Vitamin B12", "Vitamin B12 aktiv", "Vitamin B12 (Holo-TC)"),
    ),
    "folate": Marker("Folsäure", "nutrients", "B-Vitamin, wichtig für Zellteilung und Blutbildung.", ("Folat",)),
    "ferritin": Marker("Ferritin", "nutrients", "Speichereisen; steigt auch bei Entzündungen."),
    "iron": Marker("Eisen", "nutrients", "Eisen im Blut, schwankt im Tagesverlauf.", ("Fe",)),
    "transferrin": Marker("Transferrin", "nutrients", "Transporteiweiß für Eisen."),
    "transferrin_saturation": Marker(
        "Transferrinsättigung",
        "nutrients",
        "Anteil des mit Eisen beladenen Transferrins.",
        ("Transferrin-Sättigung", "TSAT", "Transferrinsaettigung"),
    ),
    "magnesium": Marker("Magnesium", "nutrients", "Mineralstoff für Muskeln und Nerven.", ("Mg",)),
    "zinc": Marker("Zink", "nutrients", "Spurenelement für Immunsystem und Stoffwechsel.", ("Zn",)),
    "selenium": Marker("Selen", "nutrients", "Spurenelement, unter anderem für die Schilddrüse."),
    "sodium": Marker("Natrium", "nutrients", "Regelt den Wasserhaushalt.", ("Na",)),
    "potassium": Marker("Kalium", "nutrients", "Wichtig für Muskeln und Herzrhythmus.", ("K",)),
    "calcium": Marker("Kalzium", "nutrients", "Mineralstoff für Knochen und Muskeln.", ("Calcium", "Ca", "Calcium gesamt")),
    "phosphate": Marker("Phosphat", "nutrients", "Mineralstoff für Knochen und Energiestoffwechsel.", ("Phosphat anorganisch", "Phosphor")),
    # Hormone
    "testosterone": Marker(
        "Testosteron",
        "hormones",
        "Geschlechtshormon, morgens am höchsten.",
        ("Testosteron gesamt", "Gesamt-Testosteron", "Gesamttestosteron"),
    ),
    "free_testosterone": Marker(
        "Freies Testosteron", "hormones", "Nicht an Eiweiß gebundener Anteil.", ("Testosteron frei", "Testosteron freies")
    ),
    "shbg": Marker("SHBG", "hormones", "Transporteiweiß für Geschlechtshormone.", ("Sexualhormon-bindendes Globulin",)),
    "estradiol": Marker("Östradiol", "hormones", "Geschlechtshormon.", ("Estradiol", "E2", "17-beta-Östradiol", "Oestradiol")),
    "progesterone": Marker("Progesteron", "hormones", "Geschlechtshormon, abhängig vom Zyklus."),
    "prolactin": Marker("Prolaktin", "hormones", "Hormon der Hirnanhangdrüse.", ("Prolactin",)),
    "lh": Marker("LH", "hormones", "Steuert die Bildung von Geschlechtshormonen.", ("Luteinisierendes Hormon",)),
    "fsh": Marker("FSH", "hormones", "Steuert Keimzellen und Zyklus.", ("Follikelstimulierendes Hormon",)),
    "cortisol": Marker("Cortisol", "hormones", "Stresshormon, schwankt stark im Tagesverlauf.", ("Kortisol", "Cortisol basal")),
    "dheas": Marker("DHEA-S", "hormones", "Vorstufe von Geschlechtshormonen.", ("DHEAS", "DHEA-Sulfat")),
    "igf1": Marker("IGF-1", "hormones", "Botenstoff des Wachstumshormons.", ("IGF-I", "Somatomedin C")),
    # Schilddrüse
    "tsh": Marker("TSH", "thyroid", "Steuerhormon der Schilddrüse.", ("TSH basal", "TSH-basal")),
    "ft3": Marker("fT3", "thyroid", "Freies Schilddrüsenhormon T3.", ("freies T3", "FT3", "Freies Trijodthyronin")),
    "ft4": Marker("fT4", "thyroid", "Freies Schilddrüsenhormon T4.", ("freies T4", "FT4", "Freies Thyroxin")),
    # Leber und Muskel
    "alt": Marker(
        "GPT (ALT)", "liver", "Enzym, vor allem aus der Leber.", ("GPT", "ALT", "ALAT", "GPT/ALT", "ALT (GPT)", "ALAT (GPT)", "GPT (ALAT)")
    ),
    "ast": Marker(
        "GOT (AST)",
        "liver",
        "Enzym aus Leber und Muskel, steigt auch nach hartem Training.",
        ("GOT", "AST", "ASAT", "GOT/AST", "AST (GOT)", "ASAT (GOT)", "GOT (ASAT)"),
    ),
    "ggt": Marker("Gamma-GT", "liver", "Enzym aus Leber und Gallenwegen.", ("GGT", "γ-GT", "g-GT", "Gamma GT", "GGT (Gamma-GT)")),
    "alp": Marker("Alkalische Phosphatase", "liver", "Enzym aus Leber und Knochen.", ("AP", "ALP", "Alk. Phosphatase")),
    "bilirubin": Marker(
        "Bilirubin", "liver", "Abbauprodukt des Blutfarbstoffs.", ("Bilirubin gesamt", "Gesamt-Bilirubin", "Bilirubin, gesamt")
    ),
    "ck": Marker(
        "Kreatinkinase (CK)",
        "liver",
        "Muskelenzym, nach hartem Training oft tagelang erhöht.",
        ("CK", "Kreatinkinase", "Creatinkinase", "CK gesamt", "CK-NAC"),
    ),
    "ldh": Marker("LDH", "liver", "Enzym aus vielen Geweben.", ("Laktatdehydrogenase",)),
    "albumin": Marker("Albumin", "liver", "Häufigstes Eiweiß im Blut."),
    "protein": Marker(
        "Gesamteiweiß", "liver", "Summe der Eiweiße im Blut.", ("Gesamteiweiss", "Eiweiß gesamt", "Protein gesamt", "Gesamtprotein")
    ),
    # Niere und Stoffwechsel
    "creatinine": Marker(
        "Kreatinin",
        "kidney",
        "Abbauprodukt aus dem Muskel; mehr Muskelmasse, höherer Wert.",
        ("Creatinin", "Krea", "Kreatinin enzym.", "Kreatinin enzymatisch", "Kreatinin (Jaffé)"),
    ),
    "egfr": Marker(
        "eGFR",
        "kidney",
        "Geschätzte Filterleistung der Niere.",
        ("GFR", "GFR (CKD-EPI)", "eGFR (CKD-EPI)", "GFR CKD-EPI", "GFR n. CKD-EPI", "GFR nach CKD-EPI", "Glomeruläre Filtrationsrate"),
    ),
    "cystatin_c": Marker("Cystatin C", "kidney", "Nierenwert, der kaum von der Muskelmasse abhängt."),
    "urea": Marker("Harnstoff", "kidney", "Abbauprodukt von Eiweiß.", ("Urea",)),
    "uric_acid": Marker("Harnsäure", "kidney", "Abbauprodukt von Purinen.", ("Harnsaeure",)),
    "homocysteine": Marker("Homocystein", "kidney", "Zwischenprodukt im Eiweißstoffwechsel."),
    # Entzündung
    "crp": Marker(
        "CRP",
        "inflammation",
        "Steigt bei Entzündungen und Infekten, auch nach harter Belastung.",
        ("C-reaktives Protein", "CRP quantitativ"),
    ),
    "hs_crp": Marker(
        "hs-CRP",
        "inflammation",
        "Empfindlich gemessenes CRP.",
        ("CRP ultrasensitiv", "CRP hochsensitiv", "CRP sensitiv", "hsCRP", "CRP-hs", "CRP (hs)", "CRP high sensitive"),
    ),
    "esr": Marker(
        "Blutsenkung (1 h)", "inflammation", "Unspezifischer Entzündungswert.", ("BSG", "BKS", "BSG 1h", "BSG 1. Stunde", "Blutsenkung")
    ),
    # Weitere
    "psa": Marker("PSA", "other", "Eiweiß der Prostata.", ("PSA gesamt",)),
    "quick": Marker("Quick", "other", "Gerinnungswert.", ("Quick-Wert", "Thromboplastinzeit", "TPZ")),
    "inr": Marker("INR", "other", "Vergleichbar gemachter Gerinnungswert."),
    "ptt": Marker("PTT", "other", "Gerinnungswert.", ("aPTT",)),
}


# Words that describe the sample or method and do not belong to the name.
NOISE = re.compile(
    r"\b(?:im\s+(?:serum|plasma|blut|edta-?blut)|i\.\s?(?:s|pl?|b)\.|serum|plasma|edta|ec4?lia|clia|photom\.?|hplc)(?=\W|$)", re.I
)
_WORD = re.compile(r"[^0-9a-zα-ωäöüß]+")


def normal(name: str) -> str:
    return _WORD.sub("", NOISE.sub(" ", name).lower())


_BY_NAME = {normal(a): key for key, m in MARKERS.items() for a in (m.label, *m.aliases)}


def find_marker(name: str) -> str | None:
    """Exact names only: “LDL/HDL-Quotient” or “Glucose im Urin” must not match."""
    return _BY_NAME.get(normal(name))


# -- units ----------------------------------------------------------------------

_UNIT_WORDS = (
    r"ml\s?/\s?min(?:\s?/\s?(?:1[.,]73\s?(?:m(?:\s{0,8}2(?![,.\d])|²|\^2)?|qm)?|KOF))?",
    r"(?:Tsd\.?|Mio\.?)\s?/\s?[µu]l",
    # Not “103 /µl”: that is the result 103. A raised exponent arrives as “10 3/µl”.
    r"(?:x\s?10\s?(?:\^|\*|E)?\s?(?:3|6|9|12|³|⁶|⁹|¹²)|10\s?(?:(?:\^|\*|E)\s?(?:3|6|9|12)|³|⁶|⁹|¹²)|10\s(?:3|6|9|12)(?=/)|10(?:3|6|9|12)(?=/)|10\s(?:9|12)(?=\s/))\s?/\s?(?:[µu]l|l)",
    r"mmol/mol(?:\s?Hb)?",
    r"[mµunp]mol/l|[mµunp]mol/d?l",
    r"[mµunp]?g/[dmµu]?l",
    r"[mµuk]?(?:IU|IE|U|E)/m?l",
    r"[µun]?kat/l",
    r"m?val/l",
    r"/[µunpf]l",
    r"[GT]pt/l|[GT]/l|l/l",
    r"mm/(?:1\.?\s?)?(?:h|Std\.?)|mm\s?n\.\s?W\.",
    r"pg|fl|%|‰|Sek\.?|sec",
)
UNIT = re.compile(r"(?<![\w,.])(?:" + "|".join(_UNIT_WORDS) + r")(?![\w/])", re.I)

# Different spellings with the same numeric value, so results of different
# laboratories can share one curve. Nothing is converted.
_SAME = {
    "g/l!": "/nl", "gpt/l": "/nl", "tsd/µl": "/nl", "10^3/µl": "/nl", "10^9/l": "/nl",
    "t/l!": "/pl", "tpt/l": "/pl", "mio/µl": "/pl", "10^6/µl": "/pl", "10^12/l": "/pl",
    "ng/ml": "µg/l", "pg/ml": "ng/l", "µg/ml": "mg/l", "mg/ml": "g/l",
    "µu/ml": "mu/l", "mu/ml": "u/l",
    "sek": "s", "sek.": "s", "sec": "s",
}  # fmt: skip
_POWERS = str.maketrans({"³": "3", "⁶": "6", "⁹": "9", "¹": "1", "²": "2"})


def tidy_unit(unit: str) -> str:
    """One spelling for display: “mg/dL” → “mg/dl”, “ug/l” → “µg/l”."""
    u = re.sub(r"\s+", "", unit).replace("μ", "µ")
    u = re.sub(r"^u(?=g/|mol/|IU/|IE/|U/|E/|l$|kat)", "µ", u)
    u = re.sub(r"/ul$", "/µl", u)
    u = re.sub(r"(?<=mol/mol)Hb$", "", u, flags=re.I)
    if u in ("G/l", "G/L", "T/l", "T/L"):
        return u[0] + "/l"
    u = re.sub(r"^10(?=(?:3|6|9|12)/)", "10^", u)
    if u in ("L/L", "L/l", "l/L"):
        return "l/l"
    if m := re.fullmatch(r"([mµk]?)(?:IU|IE|U|E)/(m?)l", u, re.I):
        return f"{m[1].lower()}U/{m[2].lower()}l"
    if m := re.fullmatch(r"(Tsd|Mio)\.?/µl", u, re.I):
        return f"{m[1].capitalize()}/µl"
    return re.sub(r"(?<=/)([dmµnpf]?)L\b", r"\1l", u)


def unit_key(unit: str) -> str:
    """Units with the same key can be compared without conversion."""
    u = tidy_unit(unit)
    if u in ("G/l", "T/l"):
        return _SAME[u.lower() + "!"]
    k = u.lower().translate(_POWERS)
    if m := re.fullmatch(r"x?10[\^*e]?(3|6|9|12)/(µl|l)", k):
        k = f"10^{m[1]}/{m[2]}"
    if k.startswith("ml/min/"):  # per 1.73 m², in many spellings
        k = "ml/min/1.73m2"
    elif re.fullmatch(r"mm/(?:1\.?)?(?:h|std\.?)", k):
        k = "mm/h"
    return _SAME.get(k, k)

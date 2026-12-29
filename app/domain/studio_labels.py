"""Reviewed production credits. Migration 0013 uses this version of the mapping."""

GROUPS = {
    "8bit": ("8-bit",),
    "AIC ASTA": ("AIC A.S.T.A.",),
    "Ajia-do": ("Ajiado", "Asia-Do"),
    "asread.": ("Asread",),
    "Cloud Hearts": ("Cloudhearts",),
    "Colored Pencil Animation": ("Colored Pencil",),
    "CoMix Wave Films": ("CoMix Wave",),
    "Diomedéa": ("Diomedea",),
    "DLE": ("DLE INC",),
    "Doga Kobo": ("Dogakobo",),
    "feel.": ("Feel",),
    "Gallop": ("Studio Gallop",),
    "Geek Toys": ("Geektoys",),
    "I.Gzwei": ("I.G Zwei",),
    "Kaname Productions": ("Kaname Production",),
    "Khara": ("Studio Khara",),
    "Kinema Citrus": ("Cinema Citrus",),
    "L²Studio": ("L² Studio",),
    "Madhouse": ("Madhouse Studios",),
    "miHoYoAnime": ("miHoYo Anime",),
    "P.A. Works": ("P.A.WORKS", "PA Works"),
    "Production +h.": ("Production +h",),
    "Sparkly Key Animation Studio": ("Sparkly Key Animation",),
    "Studio Blanc.": ("Studio Blanc",),
    "Studio Graph77": ("GRAPH77",),
    "Tear Studio": ("Tear-Studio",),
}

CASING = (
    "Arms", "Bones", "CUE", "David Production", "Enishiya", "Flat Studio", "Gonzo",
    "J.C.Staff", "Kio Studio", "Pierrot Films", "Studio Clutch", "Studio Deen",
    "Studio Durian", "Studio Jemi", "Studio KAI", "ufotable", "Wit Studio",
)
NAMES = {name.lower(): name for name in CASING}
NAMES.update({label.lower(): name for name, aliases in GROUPS.items() for label in (name, *aliases)})

# Split only known joint credits. Commas can also occur in company names.
JOINT = (
    "Yumeta Company, Graphinica",
    "Yien Animation Studio, Flying Fish Studio",
    "Bu Keneng de Shijie, Flying Fish Studio",
    "Tokyo Kids, Media Blasters, NYAV Post, Sony Music Entertainment",
    "LIDENFILMS, Kayac",
    "Sharefun Studio, AHA Entertainment",
    "Kinema Citrus, EMT Squared",
    "Studio Kai, P.A. Works",
    "Madhouse, Tatsunoko Production",
)
LABELS = {key: [name] for key, name in NAMES.items()}
for joint in JOINT:
    LABELS[joint.lower()] = [NAMES.get(part.lower(), part) for part in joint.split(", ")]


def studio_name(value):
    return NAMES.get(value.strip().lower(), value.strip())


def studio_names(values):
    result = {}
    for value in values:
        if value and value.strip():
            for name in LABELS.get(value.strip().lower(), [value.strip()]):
                result.setdefault(name.lower(), name)
    return list(result.values())

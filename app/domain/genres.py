"""Catalogue taxonomy. Each line is a path, then accepted source labels."""

DATA = """Японские
Бисёнэн|Bishounen|Bishōnen
Гендерная интрига|Gender Bending|Gender Swap|Магическая смена пола
Дзёсэй|Дзёсей|Josei
Исэкай|Исекай|Isekai|Реинкарнация|Reincarnation
Махо-сёдзё|Mahou Shoujo|Magical Girl
Меха|Mecha
Меха/Пилотируемые роботы|Piloted Robots|Real Robot
Меха/Трансформеры|Transforming Robots
Сёдзё|Сёдзе|Shoujo
Сёдзё-ай|Сёдзе-ай|Girls Love|Shoujo Ai
Сёнэн|Сёнен|Shounen
Сёнэн-ай|Сёнен-ай|Boys Love|Shounen Ai
Сэйнэн|Сейнен|Seinen
Этти|Ecchi
Классические
Вестерн|Western
Детектив|Detective
Драма|Drama
Комедия|Comedy
Мистика|Mystery
Преступный мир|Crime|Организованная преступность|Organized Crime
Преступный мир/Воры|Thieves|Thief
Преступный мир/Мафия/Якудза|Mafia|Yakuza
Преступный мир/Охотники за головами|Bounty Hunters|Bounty Hunter
Преступный мир/Пираты|Pirates
Преступный мир/Террористы|Terrorism|Terrorists
Преступный мир/Убийцы|Assassins|Assassin
Приключения|Adventure
Психология|Психологическое|Psychological
Романтика|Romance
Спорт|Sports
Триллер|Thriller
Ужасы|Horror
Фантастика|Sci-Fi|Science Fiction
Фантастика/Альтернативная реальность|Alternate Universe|Alternative Reality
Фантастика/Андроиды|Androids
Фантастика/Инопланетные расы|Aliens
Фантастика/Искусственный интеллект|Artificial Intelligence
Фантастика/Киборги|Cyborg|Cyborgs
Фантастика/Космос|Space
Фантастика/Путешествия во времени|Путешествие во времени|Time Travel
Фантастика/Силовые костюмы|Powered Suits|Power Suits
Фэнтези|Fantasy
Фэнтези/Ангелы|Angels
Фэнтези/Божества|Gods|Gods & Goddesses
Фэнтези/Вампиры|Vampire|Vampires
Фэнтези/Ведьмы|Witch|Witches
Фэнтези/Демоны|Demons
Фэнтези/Драконы|Dragons
Фэнтези/Магия|Magic
Фэнтези/Параллельные миры|Parallel World|Parallel Worlds
Фэнтези/Русалки|Mermaid|Mermaids
Фэнтези/Современное фэнтези|Urban Fantasy|Городское фэнтези
Фэнтези/Суккубы|Succubus
Фэнтези/Темное фэнтези|Dark Fantasy
Фэнтези/Темные эльфы|Dark Elf|Dark Elves
Фэнтези/Феи|Fairy|Fairies
Фэнтези/Эльфы|Elf|Elves
Экшен|Action
Экшен/Боевые искусства|Martial Arts
Экшен/Ниндзя|Ninja
Экшен/Перестрелки|Guns|Gunfights
Экшен/Самураи|Samurai
Экшен/Сражения на мечах|Swordplay|Swordsmanship
Эротика|Erotica
Другие жанры
CGDCT|Cute Girls Doing Cute Things
Авангард|Avant Garde
Удостоено наград|Award Winning
Саспенс|Suspense
Антивойна|Anti-War
Антиутопия|Dystopian|Dystopia
Безумие|Madness
Военная тематика|Военное|Military
Война|War
Гарем|Harem|Male Protagonist Harem|Female Harem
Гарем (для девочек)|Реверс-гарем|Reverse Harem|Male Harem
Игры|Games|Game|Video Game|Видеоигры|Video Games|Board Game|Death Game
Игры/Виртуальная реальность|Virtual World|Virtual Reality
Искусство|Art|Изобразительное искусство|Visual Arts
Искусство/Манга|Manga
Искусство/Музыка|Music
Исторический|Historical
Исторический/Альтернативная история|Alternate History
Киберпанк|Cyberpunk
Кулинария|Cooking|Gourmet|Гурман|Food
Лоликон|Lolicon
Машины|Cars
Мотоциклы|Motorcycles|Motorcycle
Не японское|Non-Japanese
Не японское/Китайское 3D|Chinese 3D
Нелинейный сюжет|Non-linear Narrative|Nonlinear Narrative|Achronological Order
Повседневность|Slice of Life
Политика|Politics|Political
Полицейские|Полиция|Police
Полулюди|Demi-Human|Demi-Humans
Постапокалиптика|Post-Apocalyptic
Прокси бои|Proxy Battle|Proxy Battles
Русские в аниме|Russian Characters
Сверхъестественное|Supernatural
Сверхъестественное/Зомби|Zombie|Zombies
Сверхъестественное/Призраки|Ghosts|Ghost
Сверхъестественное/Суперспособности|Super Power|Superpowers|Супер сила
Стимпанк|Steampunk
Тайный заговор|Conspiracy
Хулиганы|Delinquents
Школьная жизнь|School|Школа|School Life|School Club|Boarding School"""


def key(value):
    return value.strip().casefold().replace("ё", "е")


ALIASES = {}
PARENT = {}
TREE = {}
for line in DATA.splitlines():
    path, *labels = line.split("|")
    if not labels:
        group = TREE[path] = {}
        continue
    parent, sep, child = path.partition("/")
    name = child if sep else parent
    if sep:
        group[parent].append(name)
        PARENT[name] = parent
    else:
        group[name] = []
    for label in (name, *labels):
        ALIASES[key(label)] = name


def normalize(values, *, known_only=False):
    result = {}
    for value in values:
        if not isinstance(value, str) or not value.strip():
            continue
        name = ALIASES.get(key(value))
        if not name and known_only:
            continue
        if not name:
            name = value.strip().capitalize()
        if name in PARENT:
            result[PARENT[name]] = None
        result[name] = None
    return list(result)


def variants(name):
    canonical = ALIASES.get(key(name), name)
    names = {canonical, *(child for child, p in PARENT.items() if p == canonical)}
    return sorted({key(name), *(a for a, v in ALIASES.items() if v in names)})


def media_tags(media):
    values = list(media.get("genres") or [])
    values += [
        t["name"]
        for t in media.get("tags") or []
        if t.get("name") and (t.get("rank") or 0) >= 60 and not t.get("isMediaSpoiler")
    ]
    if media.get("countryOfOrigin") and media["countryOfOrigin"] != "JP":
        values.append("Не японское")
        if media["countryOfOrigin"] == "CN" and "Full CGI" in values:
            values.append("Китайское 3D")
    return normalize(values, known_only=True)

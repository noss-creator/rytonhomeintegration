"""The parsha of each Shabbos, for the app to name a week by (Nosson, 20 December 2026)."""

from __future__ import annotations

from datetime import date, timedelta

# The parsha of each Shabbos, by the name hdate's own list gives it. For showing
# only (Nosson, 20 December 2026): nothing the schedule runs on is read from here.
_PARSHA_NAMES = {
    "BERESHIT": "Bereishis", "NOACH": "Noach", "LECH_LECHA": "Lech Lecha", "VAYERA": "Vayeira",
    "CHAYEI_SARA": "Chayei Sara", "TOLDOT": "Toldos", "VAYETZEI": "Vayeitzei", "VAYISHLACH": "Vayishlach",
    "VAYESHEV": "Vayeishev", "MIKETZ": "Mikeitz", "VAYIGASH": "Vayigash", "VAYECHI": "Vayechi",
    "SHEMOT": "Shemos", "VAERA": "Va'eira", "BO": "Bo", "BESHALACH": "Beshalach", "YITRO": "Yisro",
    "MISHPATIM": "Mishpatim", "TERUMAH": "Teruma", "TETZAVEH": "Tetzaveh", "KI_TISA": "Ki Sisa",
    "VAYAKHEL": "Vayakhel", "PEKUDEI": "Pekudei", "VAYIKRA": "Vayikra", "TZAV": "Tzav", "SHMINI": "Shemini",
    "TAZRIA": "Tazria", "METZORA": "Metzora", "ACHREI_MOT": "Acharei Mos", "KEDOSHIM": "Kedoshim",
    "EMOR": "Emor", "BEHAR": "Behar", "BECHUKOTAI": "Bechukosai", "BAMIDBAR": "Bamidbar", "NASSO": "Naso",
    "BEHAALOTCHA": "Beha'aloscha", "SHLACH": "Shelach", "KORACH": "Korach", "CHUKAT": "Chukas",
    "BALAK": "Balak", "PINCHAS": "Pinchas", "MATOT": "Matos", "MASEI": "Masei", "DEVARIM": "Devarim",
    "VAETCHANAN": "Va'eschanan", "EIKEV": "Eikev", "REEH": "Re'eh", "SHOFTIM": "Shoftim",
    "KI_TEITZEI": "Ki Seitzei", "KI_TAVO": "Ki Savo", "NITZAVIM": "Nitzavim", "VAYEILECH": "Vayeilech",
    "HAAZINU": "Ha'azinu", "VEZOT_HABRACHA": "Vezos Habracha",
    "VAYAKHEL_PEKUDEI": "Vayakhel-Pekudei", "TAZRIA_METZORA": "Tazria-Metzora",
    "ACHREI_MOT_KEDOSHIM": "Acharei Mos-Kedoshim", "BEHAR_BECHUKOTAI": "Behar-Bechukosai",
    "CHUKAT_BALAK": "Chukas-Balak", "MATOT_MASEI": "Matos-Masei", "NITZAVIM_VAYEILECH": "Nitzavim-Vayeilech",
}


def parshas(first: date, weeks: int, diaspora: bool) -> dict[str, str]:
    """The parsha of each Shabbos from ``first`` on, by its date. A Shabbos with none, as on Yom Tov, is left out.

    Where hdate cannot say, the list is empty and the app shows none.
    """
    found: dict[str, str] = {}
    try:
        import hdate  # noqa: PLC0415 - only when wanted

        saturday = first + timedelta(days=(5 - first.weekday()) % 7)
        for _ in range(weeks):
            name = _PARSHA_NAMES.get(hdate.HDateInfo(saturday, diaspora=diaspora).parasha_obj.name)
            if name:
                found[saturday.isoformat()] = name
            saturday += timedelta(days=7)
    except Exception:  # noqa: BLE001 - shown without it
        return {}
    return found

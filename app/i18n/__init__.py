import json
from contextvars import ContextVar, Token
from pathlib import Path
from typing import Literal

MarketLocale = Literal["zh-CN", "en-US"]
DEFAULT_LOCALE: MarketLocale = "zh-CN"
SUPPORTED_LOCALES: tuple[MarketLocale, ...] = ("zh-CN", "en-US")

_locale: ContextVar[MarketLocale] = ContextVar("market_locale", default=DEFAULT_LOCALE)
_catalog_root = Path(__file__).with_name("locales")
_catalogs: dict[MarketLocale, dict[str, str]] = {
    locale: json.loads((_catalog_root / f"{locale}.json").read_text(encoding="utf-8"))
    for locale in SUPPORTED_LOCALES
}


def normalize_locale(value: str | None) -> MarketLocale | None:
    if not value:
        return None
    normalized = value.strip().lower()
    if normalized == "en" or normalized.startswith("en-"):
        return "en-US"
    if normalized == "zh" or normalized.startswith("zh-"):
        return "zh-CN"
    return None


def negotiate_locale(accept_language: str | None) -> MarketLocale:
    if not accept_language:
        return DEFAULT_LOCALE
    candidates: list[tuple[float, int, MarketLocale]] = []
    for index, item in enumerate(accept_language.split(",")):
        language, *parameters = (part.strip() for part in item.split(";"))
        locale = normalize_locale(language)
        if locale is None:
            continue
        quality = 1.0
        for parameter in parameters:
            if parameter.startswith("q="):
                try:
                    quality = float(parameter[2:])
                except ValueError:
                    quality = 0.0
        if quality > 0:
            candidates.append((quality, -index, locale))
    return max(candidates, default=(0.0, 0, DEFAULT_LOCALE))[2]


def current_locale() -> MarketLocale:
    return _locale.get()


def set_locale(locale: MarketLocale) -> Token[MarketLocale]:
    return _locale.set(locale)


def reset_locale(token: Token[MarketLocale]) -> None:
    _locale.reset(token)


def translate(
    key: str,
    *,
    locale: MarketLocale | None = None,
    **parameters: object,
) -> str:
    selected = locale or current_locale()
    try:
        message = _catalogs[selected][key]
    except KeyError as error:
        raise KeyError(f"missing {selected} translation: {key}") from error
    return message.format_map(_Parameters(parameters))


class _Parameters(dict[str, object]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


tr = translate

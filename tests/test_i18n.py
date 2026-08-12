import json
import ast
from pathlib import Path

import pytest

from app.i18n import negotiate_locale, translate


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, "zh-CN"),
        ("en-US,en;q=0.9,zh-CN;q=0.8", "en-US"),
        ("fr-FR, en;q=0.8", "en-US"),
        ("zh-TW, en-US;q=0.5", "zh-CN"),
        ("*", "zh-CN"),
    ],
)
def test_accept_language_negotiation(header, expected):
    assert negotiate_locale(header) == expected


def test_backend_catalogs_have_identical_keys_and_placeholders():
    locale_root = Path(__file__).parents[1] / "app" / "i18n" / "locales"
    zh = json.loads((locale_root / "zh-CN.json").read_text())
    en = json.loads((locale_root / "en-US.json").read_text())

    assert zh.keys() == en.keys()
    for key in zh:
        assert set(_placeholders(zh[key])) == set(_placeholders(en[key])), key
        assert not any("\u3400" <= char <= "\u9fff" for char in en[key]), key


def test_backend_user_facing_response_paths_have_no_hardcoded_chinese():
    app_root = Path(__file__).parents[1] / "app"
    violations = []
    for file in app_root.rglob("*.py"):
        if "i18n" in file.parts:
            continue
        tree = ast.parse(file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            candidates = []
            if isinstance(node, ast.keyword) and node.arg in {
                "detail",
                "message",
                "title",
                "description_template",
                "action_label",
            }:
                candidates.append(node.value)
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and node.exc.args:
                candidates.append(node.exc.args[0])
            for candidate in candidates:
                text = _literal_text(candidate)
                if any("\u3400" <= char <= "\u9fff" for char in text):
                    violations.append(f"{file.relative_to(app_root)}:{candidate.lineno} {text}")
    assert violations == []


def test_backend_translation_uses_requested_locale_and_parameters():
    assert translate("notifications.plugin_reviewed.content", locale="zh-CN", plugin="键盘控制器") == "你的插件「键盘控制器」收到了一条新评论。"
    assert translate("notifications.plugin_reviewed.content", locale="en-US", plugin="Keyboard Controller") == 'Your plugin “Keyboard Controller” received a new review.'


def _placeholders(message: str) -> list[str]:
    import string

    return [name for _, name, _, _ in string.Formatter().parse(message) if name]


def _literal_text(node: ast.AST) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            value.value
            for value in node.values
            if isinstance(value, ast.Constant) and isinstance(value.value, str)
        )
    return ""

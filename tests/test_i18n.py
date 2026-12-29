"""Язык интерфейса: выбор по умолчанию, переключение и что за ним следует.

Сетей и живых аккаунтов не нужно. Главное, что здесь проверяется, — что
обновление не переводит человеку интерфейс молча: у кого «Вахта» уже стояла,
тот остаётся на русском, а новый человек получает язык своей системы.
"""

import ast
import inspect
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import httpx  # noqa: E402
from vahta import i18n, remote, telegram, web  # noqa: E402
from vahta.i18n import L, P  # noqa: E402
from vahta.settings import Settings  # noqa: E402


class LocalService(web.Service):
    async def call(self, fn):
        result = fn(self)
        return await result if inspect.isawaitable(result) else result


class LanguageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "settings.json"

    def tearDown(self):
        i18n.set_lang("ru")
        self.tmp.cleanup()

    def test_words(self):
        i18n.set_lang("ru")
        self.assertEqual(L("ui.language"), "Язык")
        self.assertEqual(P(5, "plural.drop"), "дропов")
        self.assertEqual(P(22, "plural.drop"), "дропа")
        self.assertEqual(P(12, "plural.drop"), "дропов")
        i18n.set_lang("en")
        self.assertEqual(L("ui.language"), "Language")
        self.assertEqual(P(1, "plural.drop"), "drop")
        self.assertEqual(P(2, "plural.drop"), "drops")
        self.assertEqual(telegram._hours(90), "1 h 30 m")
        i18n.set_lang("xx")
        self.assertEqual(i18n.lang(), "ru")  # чужое значение — исходный язык

    def test_default_language(self):
        # новая установка — язык системы (здесь его задаёт переменная)
        with patch.dict(os.environ, {"VAHTA_LANG": "en"}):
            self.assertEqual(Settings(self.path).lang, "en")
            self.assertEqual(i18n.lang(), "en")
            # уже стоявшая «Вахта» без языка в настройках — по-прежнему русская
            self.path.write_text(json.dumps({"theme": "dark"}), "utf8")
            self.assertEqual(Settings(self.path).lang, "ru")
            # выбор человека сильнее системы
            self.path.write_text(json.dumps({"lang": "en"}), "utf8")
            with patch.dict(os.environ, {"VAHTA_LANG": "ru"}):
                self.assertEqual(Settings(self.path).lang, "en")

    async def test_switch_through_api(self):
        with patch.dict(os.environ, {"VAHTA_LANG": "ru"}):
            service = LocalService()
            service.settings = Settings(self.path)
        with patch.object(web, "_service", service):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web.api),
                                         base_url="http://127.0.0.1:8420") as client:
                page = (await client.get("/")).text
                self.assertIn('<html lang="ru">', page)

                for code in i18n.LANGS:
                    with self.subTest(code=code):
                        answer = await client.post("/api/settings", json={"lang": code})
                        self.assertEqual(answer.json()["lang"], code)
                        self.assertEqual(i18n.lang(), code)
                        self.assertEqual(Settings(self.path).lang, code)
                        page = await client.get("/")
                        self.assertIn(f'<html lang="{code}">', page.text)
                        self.assertEqual(page.headers["cache-control"], "no-store")
                        self.assertIn(f'<html lang="{code}">', remote.login_page())
                        blob = page.text.split('id="translations">', 1)[1].split("</script>", 1)[0]
                        data = json.loads(blob)
                        self.assertEqual(data["languages"], i18n.LANGS)
                        self.assertEqual(data["words"]["ui.language"], L("ui.language"))
                        self.assertNotIn("telegram.help", data["words"])

                # Мусор не меняет сохранённый выбор.
                previous = i18n.lang()
                await client.post("/api/settings", json={"lang": "../../xx"})
                self.assertEqual(i18n.lang(), previous)
                self.assertEqual(Settings(self.path).lang, previous)

    def test_region_and_installer(self):
        for raw, code in (("es_MX.UTF-8", "es-MX"), ("es-ES", "es"), ("pt_PT", "pt"),
                          ("zh-Hans-CN", "zh-CN"), ("ja_JP", "ja"), ("de-AT", "de"),
                          ("unknown", None)):
            self.assertEqual(i18n.normalize(raw), code)
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "executable", str(self.path.with_name("Vahta.exe"))), \
                patch.dict(os.environ, {"VAHTA_LANG": ""}):
            self.path.with_name("setup-lang.txt").write_text("es-MX", "ascii")
            self.assertEqual(Settings(self.path).lang, "es-MX")
            with patch.dict(os.environ, {"VAHTA_LANG": "zh_CN.UTF-8"}):
                self.assertEqual(Settings(self.path).lang, "zh-CN")
            self.path.write_text('{"lang": "fr"}', "utf8")
            self.assertEqual(Settings(self.path).lang, "fr")
            self.path.write_text('{"lang": []}', "utf8")
            self.assertEqual(Settings(self.path).lang, "ru")

    def test_catalog_contract(self):
        # Читаем непосредственно файлы, чтобы резервный английский перевод
        # не мог скрыть пропущенную строку.
        def unique(pairs):
            result = dict(pairs)
            self.assertEqual(len(result), len(pairs), "Повтор ключа в переводе")
            return result

        def signature(value):
            return sorted(re.findall(r"{\w+}|<[^>]*>|\n", value))

        expected = i18n.catalog("en")
        self.assertEqual({f.stem for f in i18n.LOCALES.glob("*.json")}, set(i18n.LANGS))
        for code in i18n.LANGS:
            with self.subTest(code=code):
                raw = (i18n.LOCALES / f"{code}.json").read_text("utf8")
                words = json.loads(raw, object_pairs_hook=unique)
                self.assertEqual(words.keys(), expected.keys())
                categories = {"other"} | {i18n.plural_category(code, n) for n in range(201)}
                for key, ref in expected.items():
                    value = words[key]
                    if isinstance(ref, dict):
                        self.assertEqual(value.keys(), categories, key)
                        self.assertTrue(all(form.strip() for form in value.values()), key)
                        continue
                    self.assertTrue(value.strip(), key)
                    self.assertEqual(signature(value), signature(ref), key)
                    self.assertNotIn("�", value, key)
                    value.format_map(dict.fromkeys(re.findall(r"{(\w+)}", ref), "test"))
                for cmd in ("/plan", "/status", "/watchlist", "/history", "/add", "/pause off"):
                    self.assertIn(cmd, words["telegram.help"])
                self.assertIn("/pause 2ч" if code == "ru" else "/pause 2h", words["telegram.help"])
                self.assertIn("/help", words["telegram.unknown"])
                self.assertIn("/start", words["ui.bot_token_help"])

    def test_referenced_keys_and_params(self):
        words = i18n.catalog("en")
        text = web.PAGE.read_text("utf8")
        used = set(re.findall(r'(?:{{|")((?:ui|plural)\.\w+)(?:}}|")', text))
        self.assertFalse(used - words.keys())
        self.assertEqual({k for k in used if k.startswith("ui.")},
                         {k for k in words if k.startswith("ui.")})
        for path in Path(i18n.__file__).parent.glob("*.py"):
            tree = ast.parse(path.read_text("utf8"))
            for call in ast.walk(tree):
                if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                    continue
                if call.func.id not in ("L", "P", "Message"):
                    continue
                arg = call.args[1 if call.func.id == "P" else 0]
                if not isinstance(arg, ast.Constant):
                    continue
                key = arg.value
                self.assertIn(key, words)
                if call.func.id != "P":
                    self.assertEqual(set(re.findall(r"{(\w+)}", words[key])),
                                     {kw.arg for kw in call.keywords}, key)

    def test_script_and_html_are_separate(self):
        sample = '</script><b>"quoted"</b>'
        with patch.object(i18n, "catalog", return_value={"ui.vahta": sample}):
            page = i18n.render_page("<title>{{ui.vahta}}</title>{{catalog}}")
        self.assertNotIn("</script>", page)
        self.assertIn("&lt;/script&gt;", page)
        self.assertEqual(json.loads(page.split("</title>")[1])["words"]["ui.vahta"], sample)

    def test_server_login_page(self):
        i18n.set_lang("en")
        page = remote.login_page()
        self.assertIn('<html lang="en">', page)
        self.assertIn("Sign in", page)
        self.assertNotIn("{", page.split("<style>")[0])  # все подстановки на месте
        i18n.set_lang("ru")
        self.assertIn("Пароль ВАХТЫ", remote.login_page())


if __name__ == "__main__":
    unittest.main()

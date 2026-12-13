import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

PROJECT = Path(__file__).resolve().parent


class RagTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(dir=PROJECT)
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.docs = self.directory / "docs"
        self.docs.mkdir()
        for name in ("returns.md", "delivery.md"):
            shutil.copyfile(PROJECT / "docs" / name, self.docs / name)
        self.run_rag("index")

    def run_rag(self, *args):
        result = subprocess.run(
            [sys.executable, str(PROJECT / "rag.py"), *args],
            cwd=self.directory,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_returns(self):
        output = self.run_rag("search", "В какой срок можно оформить возврат?")
        self.assertIn("returns.md — абзац 1", output)
        self.assertIn("14 дней", output)

    def test_delivery(self):
        output = self.run_rag("search", "Сколько занимает доставка по городу?")
        self.assertTrue(output.startswith("delivery.md — абзац 1"))
        self.assertIn("2 рабочих дня", output)

    def test_delivery_price(self):
        output = self.run_rag("search", "Какая цена доставки по городу?")
        self.assertTrue(output.startswith("delivery.md — абзац 1"))
        self.assertIn("Доставка по городу занимает 2 рабочих дня.", output)
        self.assertNotIn("цена", output.casefold())
        self.assertNotIn("руб", output.casefold())

    def test_no_matches(self):
        for command in ("search", "prepare"):
            with self.subTest(command=command):
                self.assertEqual(
                    self.run_rag(command, "квазипароль").strip(),
                    "Подходящих фрагментов нет",
                )

    def test_prepare_with_keywords(self):
        output = self.run_rag("prepare", "Отправление?", "--keywords", "доставка")
        self.assertTrue(output.startswith("Вопрос\nОтправление?\n"))
        self.assertIn("delivery.md — абзац 1", output)
        self.assertIn("В этих материалах ответа нет", output)

    def test_rebuild_replaces_old_text(self):
        path = self.docs / "returns.md"
        source = path.read_text(encoding="utf-8")
        path.write_text(source.replace("14 дней", "21 день"), encoding="utf-8")
        self.run_rag("index")
        output = self.run_rag("prepare", "В какой срок можно оформить возврат?")
        self.assertIn("21 день", output)
        self.assertNotIn("14 дней", output)

    def test_rebuild_removes_moved_file(self):
        (self.docs / "returns.md").rename(self.directory / "returns.md")
        self.run_rag("index")
        self.assertEqual(
            self.run_rag("search", "возврат").strip(), "Подходящих фрагментов нет"
        )

    def test_nested_document_and_long_paragraph(self):
        subdirectory = self.docs / "nested"
        subdirectory.mkdir()
        (subdirectory / "sample.TXT").write_text(
            "\n\n" + "а" * 1200 + "маркер\n  \nследующий", encoding="utf-8"
        )
        self.run_rag("index")
        self.assertIn(
            "nested/sample.TXT — абзац 1, фрагмент 2\nмаркер",
            self.run_rag("search", "МАРКЕР"),
        )
        self.assertIn(
            "nested/sample.TXT — абзац 2, фрагмент 1",
            self.run_rag("search", "следующий"),
        )


if __name__ == "__main__":
    unittest.main()

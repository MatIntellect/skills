import contextlib
import io
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import rag


class RagTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="test-rag-", dir=rag.ROOT)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.docs = self.root / "docs"
        self.docs.mkdir()
        self.index = self.root / "index.sqlite3"
        self.write("returns.md", "Возврат товара можно оформить в течение 14 дней.")
        self.write("nested/delivery.TXT", "Доставка по городу занимает 2 рабочих дня.")
        self.assertEqual(self.sync(), dict(added=2, updated=0, removed=0, read=2))

    def write(self, name, body):
        path = self.docs / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        return path

    def sync(self, full=False):
        return rag.sync(self.docs, self.index, full)

    def search(self, words):
        return rag.search(self.index, words)

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(rag, "ROOT", self.root), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rag.main(args)
        return code, out.getvalue(), err.getvalue()

    def test_incremental_reads_and_writes(self):
        connect = sqlite3.connect
        totals = []
        writes = []

        class TracedConnection(sqlite3.Connection):
            def close(self):
                totals.append(self.total_changes)
                super().close()

        def traced_connect(*args, **kwargs):
            db = connect(*args, **kwargs, factory=TracedConnection)
            db.set_trace_callback(writes.append)
            return db

        with patch.object(rag, "read_file", wraps=rag.read_file) as reads:
            with patch.object(rag.sqlite3, "connect", traced_connect):
                self.assertEqual(self.sync(), dict(added=0, updated=0, removed=0, read=0))
                reads.assert_not_called()
                self.assertEqual(totals[-1], 0)
                writes.clear()
                updated = self.write("returns.md", "Возврат товара можно оформить в течение 21 дня.")
                self.assertEqual(self.sync(), dict(added=0, updated=1, removed=0, read=1))
                reads.assert_called_once_with(updated, rag.signature(updated.stat()))
                self.assertGreater(totals[-1], 0)
                mutations = [line for line in writes if line.lstrip().startswith(("DELETE", "INSERT"))]
                self.assertTrue(any("DELETE FROM fragments" in line for line in mutations))
                self.assertFalse(any("delivery" in line for line in mutations))
        self.assertIn("21 дня", self.search("возврат")[0][3])
        self.assertEqual(self.search("14"), [])
        self.assertTrue(self.search("доставка"))

    def test_move_file_and_search_without_docs(self):
        (self.docs / "returns.md").rename(self.root / "returns.md")
        self.assertEqual(self.sync(), dict(added=0, updated=0, removed=1, read=0))
        self.assertFalse(self.search("возврат"))
        self.docs.rename(self.root / "offline")
        with patch.object(rag, "scan", side_effect=AssertionError("search accessed docs")), patch.object(
            rag, "read_file", side_effect=AssertionError("search opened a document")
        ):
            code, out, _ = self.cli("search", "доставка")
        self.assertEqual(code, 0)
        self.assertIn("nested/delivery.TXT", out)
        code, _, err = self.cli("sync")
        self.assertEqual(code, 1)
        self.assertIn("Предыдущая версия индекса сохранена", err)
        self.assertTrue(self.search("доставка"))

    def test_rollback_after_first_write_on_nested_decode_error(self):
        self.write("returns.md", "Возврат через 21 день.")
        (self.docs / "nested/delivery.TXT").write_bytes(b"\xff")
        connect = sqlite3.connect
        statements = []

        def trace(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.set_trace_callback(statements.append)
            return db

        with patch.object(rag.sqlite3, "connect", trace):
            code, _, err = self.cli("sync")
        self.assertEqual(code, 1)
        self.assertIn("delivery.TXT", err)
        self.assertIn("Предыдущая версия индекса сохранена", err)
        insert = next(i for i, sql in enumerate(statements)
                      if sql.startswith("INSERT INTO fragments") and "21 день" in sql)
        self.assertGreater(statements.index("ROLLBACK"), insert)
        self.assertIn("14 дней", self.search("возврат")[0][3])
        self.assertTrue(self.search("доставка"))
        self.assertFalse(self.search("21"))

    def test_traversal_and_read_errors_preserve_index(self):
        real_scandir = os.scandir

        def scandir(path):
            if path == self.docs / "nested":
                raise PermissionError("обход подпапки")
            return real_scandir(path)

        self.write("returns.md", "Возврат через 21 день.")
        with patch.object(rag.os, "scandir", side_effect=scandir):
            self.assertEqual(self.cli("sync")[0], 1)
        with patch.object(rag, "read_file", side_effect=PermissionError("чтение файла")):
            self.assertEqual(self.cli("sync")[0], 1)
        self.assertIn("14 дней", self.search("возврат")[0][3])

    def test_full_sync_with_same_size_and_mtime(self):
        path = self.docs / "returns.md"
        info = path.stat()
        path.write_bytes(path.read_bytes().replace(b"14", b"21"))
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assertEqual(rag.signature(path.stat()), rag.signature(info))
        self.assertEqual(self.sync()["read"], 0)
        self.assertTrue(self.search("14"))
        self.assertEqual(self.sync(full=True), dict(added=0, updated=1, removed=0, read=2))
        self.assertFalse(self.search("14"))
        self.assertTrue(self.search("21"))
        self.assertEqual(self.sync(full=True), dict(added=0, updated=0, removed=0, read=2))

    def test_keywords_preserve_original_question_and_quote(self):
        question = "Сколько времени есть, чтобы сдать покупку?"
        self.assertFalse(self.search(question))
        code, out, _ = self.cli("prepare", question, "--keywords", "возврат")
        self.assertEqual(code, 0)
        self.assertIn(question, out)
        self.assertIn("returns.md, абзац 1, фрагмент 1", out)
        self.assertIn((self.docs / "returns.md").read_text(encoding="utf-8"), out)

    def test_no_matches_and_no_match_for_stop_words(self):
        for command in ("search", "prepare"):
            for query in ("космодром", 'как «и» "по"'):
                with self.subTest(command=command, query=query):
                    self.assertEqual(self.cli(command, query), (0, rag.NO_RESULTS + "\n", ""))
        with patch.object(rag.sqlite3, "connect", side_effect=AssertionError("unexpected connection")):
            self.assertEqual(self.search("как и по"), [])

    def test_limit_ties_quotes_and_literal_operators(self):
        for n in reversed(range(8)):
            self.write(f"{n}.md", "Маркер")
        self.sync()
        rows = self.search('"маркер" OR "нет" -- (NOT слово) *')
        self.assertEqual([row[0] for row in rows], [f"{n}.md" for n in range(5)])

    def test_fragments_preserve_text_and_paragraph_numbers(self):
        body = "первая\r\nстрока\r\n\r\n" + "ю" * 2403 + "\n\n" + ("слово " * 300).strip()
        fragments = list(rag.split_fragments(body))
        self.assertEqual(fragments[0], (1, 1, "первая\r\nстрока"))
        self.assertEqual([len(row[2]) for row in fragments if row[0] == 2], [1200, 1200, 3])
        self.assertEqual(" ".join(row[2] for row in fragments if row[0] == 3), ("слово " * 300).strip())
        self.assertTrue(all(0 < len(row[2]) <= 1200 and row[2] in body for row in fragments))

    def test_prepare_stays_within_excerpt_budget(self):
        for n in range(6):
            self.write(f"large{n}.md", "маркер " + "ю" * 1193)
        self.sync()
        code, out, _ = self.cli("prepare", "маркер")
        self.assertEqual(code, 0)
        excerpts = [line for line in out.splitlines() if line.startswith("маркер ")]
        self.assertEqual(len(excerpts), 5)
        self.assertEqual(sum(map(len, excerpts)), 6000)

    def test_skips_symlinks_and_unsupported_files(self):
        target = self.root / "outside.txt"
        target.write_text("секретмаркер", encoding="utf-8")
        try:
            (self.docs / "linked.txt").symlink_to(target)
            (self.docs / "linked-dir").symlink_to(self.root, target_is_directory=True)
        except (OSError, NotImplementedError) as error:
            self.skipTest(str(error))
        self.write("ignored.pdf", "секретмаркер")
        self.assertEqual(self.sync()["read"], 0)
        self.assertFalse(self.search("секретмаркер"))

    def test_rejects_file_changed_during_read(self):
        path = self.docs / "returns.md"
        before = rag.signature(path.stat())
        real_fstat = os.fstat
        calls = 0

        def touching_fstat(fd):
            nonlocal calls
            calls += 1
            if calls == 2:
                with path.open("ab") as stream:
                    stream.write(b"!")
            return real_fstat(fd)

        with patch.object(rag.os, "fstat", side_effect=touching_fstat):
            with self.assertRaisesRegex(OSError, "во время чтения"):
                rag.read_file(path, before)
        self.assertIn("14 дней", self.search("возврат")[0][3])


if __name__ == "__main__":
    unittest.main()

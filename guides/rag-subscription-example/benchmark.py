"""Замер SQLite FTS5 на 100 000 искусственных фрагментах."""

from contextlib import closing
from pathlib import Path
from statistics import median
import sqlite3
from tempfile import TemporaryDirectory
from time import perf_counter

import rag

FILE_COUNT = 100
PARAGRAPHS = 1000
REPEATS = 20


def timed(operation, *args):
    start = perf_counter()
    result = operation(*args)
    return result, (perf_counter() - start) * 1000


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    rag.probe_fts5()
    with TemporaryDirectory(prefix="benchmark-", dir=rag.ROOT) as temp:
        root = Path(temp)
        docs = root / "docs"
        docs.mkdir()
        index = root / "index.sqlite3"
        for file_no in range(FILE_COUNT):
            path = docs / f"{file_no:03}.txt"
            with path.open("w", encoding="utf-8") as stream:
                for paragraph in range(PARAGRAPHS):
                    marker = "редкомаркер " if (file_no, paragraph) == (73, 412) else ""
                    stream.write(f"{marker}частомаркер склад запись {file_no} номер {paragraph}.\n\n")

        counts, elapsed = timed(rag.sync, docs, index)
        check(counts == dict(added=100, updated=0, removed=0, read=100), str(counts))
        with closing(sqlite3.connect(index)) as db:
            total = db.execute("SELECT count(*) FROM fragments").fetchone()[0]
            common = db.execute(
                "SELECT count(*) FROM fragments WHERE fragments MATCH ?", ("частомаркер",)
            ).fetchone()[0]
        check(total == FILE_COUNT * PARAGRAPHS == common, "Неверный размер корпуса")
        print(f"Фрагментов: {total:,}. Совпадений по частому слову: {common:,}.")
        print(f"Первый sync: {elapsed:.2f} мс, перечитано {counts['read']}.")
        counts, elapsed = timed(rag.sync, docs, index)
        check(counts == dict(added=0, updated=0, removed=0, read=0), str(counts))
        print(f"Повторный sync: {elapsed:.2f} мс, перечитано {counts['read']}.")

        edited = docs / "073.txt"
        body = edited.read_text(encoding="utf-8")
        edited.write_text(body.replace("редкомаркер", "новыймаркер"), encoding="utf-8")
        counts, elapsed = timed(rag.sync, docs, index)
        check(counts == dict(added=0, updated=1, removed=0, read=1), str(counts))
        check(not rag.search(index, "редкомаркер"), "Старый маркер остался")
        print(f"sync после правки: {elapsed:.2f} мс, перечитано {counts['read']}.")
        for name, query, expected_count, source in (
            ("Редкий запрос", "новыймаркер", 1, ("073.txt", 413)),
            ("Частый запрос", "частомаркер", 5, ("000.txt", 1)),
            ("Запрос без совпадений", "отсутствующиймаркер", 0, None),
        ):
            samples = []
            for _ in range(REPEATS):
                rows, elapsed = timed(rag.search, index, query)
                check(len(rows) == expected_count, f"{name}: неверное число результатов")
                if source:
                    check(any(row[:2] == source and query in row[3] for row in rows),
                          f"{name}: ожидаемый источник отсутствует")
                samples.append(elapsed)
            print(f"{name}: медиана {median(samples):.3f} мс "
                  f"({REPEATS} запусков), выдано {expected_count}.")


if __name__ == "__main__":
    main()

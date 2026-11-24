"""Reversibly retire the old source roots without deleting local user data.

Run from the repository root with --apply. Without it only the moves are shown.
Original configuration and changed path-bearing files remain in the private
legacy archive. Existing destinations are never overwritten.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3


OLD_ROOTS = ("PPT-Agent", "TeachingFlow", "PromptTemplate", "集成路由V1.0")
RUNTIME_MOVES = (
    ("TeachingFlow/runs", "teaching_flow/runs"),
    ("TeachingFlow/state", "teaching_flow/state"),
    ("TeachingFlow/.work", "teaching_flow/work"),
    ("TeachingFlow/dist", "teaching_flow/dist"),
    ("TeachingFlow/recovered", "teaching_flow/recovered"),
    ("TeachingFlow/classroom/decks", "classroom/decks"),
    ("TeachingFlow/classroom/pptx", "classroom/pptx"),
    ("TeachingFlow/classroom/.cache", "classroom/.cache"),
    ("TeachingFlow/classroom/student_memory.json", "classroom/student_memory.json"),
    ("PPT-Agent/runs", "ppt_agent/runs"),
    ("集成路由V1.0/templates", "integration/templates"),
    ("集成路由V1.0/ppt", "integration/ppt"),
)


def env_values(text):
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


class LayoutMigration:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.storage = self.root / "backend" / "storage"
        self.archive = self.storage / "legacy"
        self.journal_path = self.archive / "layout-migration.json"
        self.journal = {"moves": [], "configuration": {}, "path_backups": []}
        if self.journal_path.is_file():
            self.journal = json.loads(self.journal_path.read_text(encoding="utf-8"))

    def checked(self, path):
        path = Path(path).resolve()
        if path == self.root or not path.is_relative_to(self.root):
            raise ValueError("Migration paths must stay inside the repository")
        return path

    def save(self):
        self.archive.mkdir(parents=True, exist_ok=True)
        self.journal_path.write_text(json.dumps(self.journal, ensure_ascii=False, indent=2), encoding="utf-8")

    def move(self, source, destination):
        source, destination = self.checked(source), self.checked(destination)
        if not source.exists():
            return
        if destination.exists():
            if source.is_dir() and destination.is_dir():
                # May resume after an interrupted move. Every leaf still uses
                # the same no-overwrite check; existing data always wins.
                for child in list(source.iterdir()):
                    self.move(child, destination / child.name)
                return
            if source.is_file() and destination.is_file() and source.read_bytes() == destination.read_bytes():
                return
            raise FileExistsError(f"Refusing to overwrite {destination.relative_to(self.root)}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        source.rename(destination)
        self.journal["moves"].append({"from": str(source.relative_to(self.root)), "to": str(destination.relative_to(self.root))})
        self.save()

    def configuration(self):
        source = self.archive / "PPT-Agent" / ".env"
        destination = self.root / "backend" / ".env"
        if not source.is_file() or destination.exists():
            return
        original = source.read_text(encoding="utf-8-sig")
        values = env_values(original)
        additions = []
        classroom = self.archive / "TeachingFlow" / "classroom" / ".env"
        if classroom.is_file():
            for line in classroom.read_text(encoding="utf-8-sig").splitlines():
                parsed = env_values(line)
                if not parsed:
                    continue
                key, value = next(iter(parsed.items()))
                # Keep the selected PPT provider and credentials. Do not import
                # the retired UI's PORT, HOST or fixed demo DECK_ID.
                supported = key.startswith(("TTS_", "CLASSROOM_", "LLM_", "DEEPSEEK_", "OPENAI_", "OLLAMA_", "OPENCODE_", "QWEN_ASR_", "INTENT_"))
                if supported and value and not values.get(key):
                    additions.append(line)
                    values[key] = value
        suffix = "\n\n# Classroom settings retained during backend consolidation\n" + "\n".join(additions) + "\n" if additions else "\n"
        with destination.open("x", encoding="utf-8", newline="") as stream:
            stream.write(original.rstrip("\r\n") + suffix)
        current = env_values(destination.read_text(encoding="utf-8"))
        assert all(current.get(key) == value for key, value in env_values(original).items() if value)
        self.journal["configuration"] = {"path": "backend/.env", "original_sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "added_keys": sorted(env_values("\n".join(additions)))}
        self.save()

    def replacements(self):
        mappings = [(self.root / old, self.storage / new) for old, new in RUNTIME_MOVES]
        mappings += [(self.root / "TeachingFlow" / "classroom", self.root / "backend/modules/teaching_flow/classroom"),
                     (self.root / "TeachingFlow", self.root / "backend/modules/teaching_flow"),
                     (self.root / "PPT-Agent", self.root / "backend/modules/ppt_agent"),
                     (self.root / "PromptTemplate", self.root / "backend/modules/prompt_template"),
                     (self.root / "集成路由V1.0", self.root / "backend/modules/integration")]
        pairs = {}
        for old, new in mappings:
            for a, b in ((str(old), str(new)), (old.as_posix(), new.as_posix())):
                pairs[a] = b
                pairs[a.replace("\\", "\\\\")] = b.replace("\\", "\\\\")
        return sorted(pairs.items(), key=lambda item: len(item[0]), reverse=True)

    def rewritten(self, text):
        for old, new in self.replacements():
            text = text.replace(old, new)
        return text

    def backup(self, path):
        destination = self.checked(self.archive / "path-backups" / path.relative_to(self.storage))
        if not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
            self.journal["path_backups"].append(str(path.relative_to(self.root)))
            self.save()

    def rebase_history(self):
        for directory in (self.storage / "teaching_flow", self.storage / "classroom", self.storage / "ppt_agent", self.storage / "integration"):
            if not directory.exists():
                continue
            for path in directory.rglob("*"):
                if not path.is_file() or path.suffix.lower() not in {".json", ".yaml", ".yml", ".md", ".txt"}:
                    continue
                self.checked(path)
                try:
                    raw = path.read_bytes()
                    text = raw.decode("utf-8")
                except (UnicodeError, OSError):
                    continue
                changed = self.rewritten(text)
                if changed != text:
                    self.backup(path)
                    path.write_bytes(changed.encode("utf-8"))
        database = self.storage / "teaching_flow" / "state" / "classroom.sqlite"
        if not database.is_file():
            return
        backup = self.archive / "classroom-before-path-rewrite.sqlite"
        with closing(sqlite3.connect(database)) as connection:
            if not backup.exists():
                with closing(sqlite3.connect(backup)) as original:
                    connection.backup(original)
            with connection:
                # Only the separate historical classroom database is rebased.
                # The authenticated backend/data/mat.sqlite is never opened.
                tables = connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
                for (table,) in tables:
                    quoted_table = '"' + table.replace('"', '""') + '"'
                    columns = connection.execute(f"PRAGMA table_info({quoted_table})").fetchall()
                    for column in columns:
                        if "TEXT" not in column[2].upper():
                            continue
                        quoted_column = '"' + column[1].replace('"', '""') + '"'
                        for old, new in self.replacements():
                            connection.execute(f"UPDATE {quoted_table} SET {quoted_column}=replace({quoted_column},?,?) WHERE instr({quoted_column},?)>0", (old, new, old))

    def apply(self):
        for required in ("backend/modules/ppt_agent", "backend/modules/teaching_flow", "backend/modules/prompt_template"):
            if not (self.root / required).is_dir():
                raise RuntimeError("Canonical backend source must exist before retiring old roots")
        for name in OLD_ROOTS:
            self.move(self.root / name, self.archive / name)
        self.configuration()
        for old, new in RUNTIME_MOVES:
            self.move(self.archive / old, self.storage / new)
        self.rebase_history()
        self.save()
        return {"archived_roots": [name for name in OLD_ROOTS if (self.archive / name).exists()], "moves": len(self.journal["moves"]), "rebased_files": len(self.journal["path_backups"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Perform reversible moves; default only shows the plan")
    arguments = parser.parse_args()
    migration = LayoutMigration(Path(__file__).resolve().parents[2])
    if not arguments.apply:
        print(json.dumps({"archive": "backend/storage/legacy", "configuration": "backend/.env", "retire": list(OLD_ROOTS), "runtime": dict(RUNTIME_MOVES)}, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(migration.apply(), ensure_ascii=False))


if __name__ == "__main__":
    main()

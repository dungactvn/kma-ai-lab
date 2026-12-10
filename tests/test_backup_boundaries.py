import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

from backup_data import export_data


class BackupBoundaryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "data"
        self.data.mkdir()
        with closing(sqlite3.connect(self.data / "kmai.sqlite3")) as db:
            db.execute("CREATE TABLE runs (id INTEGER)")

    def test_preserves_non_archive_destination(self):
        config = self.root / "api_keys.local.json"
        config.write_bytes(b"{}")
        with self.assertRaises(ValueError):
            export_data(self.data, config)
        self.assertEqual(config.read_bytes(), b"{}")

    def test_archives_only_database(self):
        (self.data / "results.jsonl").write_text("{}")
        output = self.root / "snapshot.ZIP"
        export_data(self.data, output)
        with ZipFile(output) as archive:
            self.assertEqual(archive.namelist(), ["data/kmai.sqlite3"])
            self.assertIsNone(archive.testzip())

    def make_link(self, link, target):
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("System does not permit symbolic links")

    def test_preserves_output_link_target(self):
        target = self.root / "private.json"
        target.write_bytes(b"{}")
        link = self.root / "snapshot.zip"
        self.make_link(link, target)
        with self.assertRaises(ValueError):
            export_data(self.data, link)
        self.assertEqual(target.read_bytes(), b"{}")

    def test_external_database_does_not_replace_previous_archive(self):
        target = self.root / "outside.sqlite3"
        target.write_bytes((self.data / "kmai.sqlite3").read_bytes())
        self.make_link(self.data / "linked.sqlite3", target)
        output = self.root / "backup.zip"
        output.write_bytes(b"existing")
        with self.assertRaises(ValueError):
            export_data(self.data, output)
        self.assertEqual(output.read_bytes(), b"existing")

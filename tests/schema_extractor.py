#!/usr/bin/env python3
"""Tests for the SQLite database file schema extractor."""

import io
import os
import sys
import tempfile
import unittest

import artifacts

from dfvfs.helpers import command_line as dfvfs_command_line
from dfvfs.helpers import volume_scanner as dfvfs_volume_scanner
from dfvfs.lib import errors as dfvfs_errors

from sqliterc import schema_extractor

from tests import test_lib


class TestSQLiteSchemaExtractor(schema_extractor.SQLiteSchemaExtractor):
    """SQLite database file schema extractor that records retrieved schemas.

    The schema is not read with SQLite, instead the file data is recorded and
    a predefined schema is returned.

    Attributes:
      file_data (list[bytes]): data of the files of which the schema was
          retrieved.
      schema (dict[str, str]): schema to return.
    """

    def __init__(self, artifact_definitions, schema=None):
        """Initializes a SQLite database file schema extractor.

        Args:
          artifact_definitions (str): path to a single artifact definitions
              YAML file or a directory of definitions YAML files.
          schema (Optional[dict[str, str]]): schema to return.
        """
        super().__init__(artifact_definitions)
        self.file_data = []
        self.schema = schema

    def _GetDatabaseSchemaFromFileObject(self, file_object):
        """Records the file data and returns the predefined schema.

        Args:
          file_object (dfvfs.FileIO): file-like object of the SQLite 3 database.

        Returns:
          dict[str, str]: predefined schema.
        """
        file_object.seek(0, os.SEEK_SET)
        self.file_data.append(file_object.read())
        return self.schema


class TestSmallBufferSQLiteSchemaExtractor(schema_extractor.SQLiteSchemaExtractor):
    """SQLite database file schema extractor with a small read buffer."""

    _READ_BUFFER_SIZE = 1536 * 1024


class TestVolumeScannerMediator(dfvfs_command_line.CLIVolumeScannerMediator):
    """Volume scanner mediator that selects the first partition.

    Attributes:
      volume_identifiers (list[str]): identifiers of the available partitions.
    """

    def __init__(self):
        """Initializes a volume scanner mediator."""
        super().__init__()
        self.volume_identifiers = None

    def GetPartitionIdentifiers(self, volume_system, volume_identifiers):
        """Records the available partitions and selects the first one.

        Args:
          volume_system (dfvfs.TSKVolumeSystem): volume system.
          volume_identifiers (list[str]): identifiers of the available partitions.

        Returns:
          list[str]: identifier of the first partition.
        """
        self.volume_identifiers = volume_identifiers
        return volume_identifiers[:1]


class SQLiteSchemaExtractorTest(test_lib.BaseTestCase):
    """Tests for the SQLite database file schema extractor."""

    # pylint: disable=protected-access

    _ARTIFACT_DEFINITIONS_PATH = os.path.join(
        os.path.dirname(artifacts.__file__), "data"
    )
    if not os.path.isdir(_ARTIFACT_DEFINITIONS_PATH):
        _ARTIFACT_DEFINITIONS_PATH = os.path.join("/", "usr", "share", "artifacts")

    # Artifact definitions that cover the different source path formats.
    _TEST_ARTIFACT_DEFINITIONS = """\
name: ChromiumBasedBrowsersCookiesDatabaseFile
doc: Test file source with a parameter.
sources:
- type: FILE
  attributes:
    paths: ['%%users.homedir%%/Profile/Cookies']
---
name: ChromiumBasedBrowsersFaviconsDatabaseFile
doc: Test path source with a wildcard and a Windows separator.
sources:
- type: PATH
  attributes:
    paths: ['\\Data\\*\\Favicons']
    separator: '\\'
---
name: ChromiumBasedBrowsersHistoryDatabaseFile
doc: Test directory source with a single character and an empty segment.
sources:
- type: DIRECTORY
  attributes:
    paths: ['/x//History']
---
name: ChromiumBasedBrowsersLoginDataDatabaseFile
doc: Test source without paths.
sources:
- type: COMMAND
  attributes:
    cmd: 'ls'
    args: []
"""

    _TEST_SCHEMA = {"b": "CREATE TABLE b (name TEXT)"}

    def _CreateArtifactDefinitionsFile(self, directory):
        """Creates a file with the test artifact definitions.

        Args:
          directory (str): path of the directory to create the file in.

        Returns:
          str: path of the artifact definitions file.
        """
        path = os.path.join(directory, "artifacts.yaml")
        with open(path, "w", encoding="utf-8") as file_object:
            file_object.write(self._TEST_ARTIFACT_DEFINITIONS)

        return path

    def _CreateExtractor(self, schema=None):
        """Creates an extractor with the test artifact definitions.

        Args:
          schema (Optional[dict[str, str]]): schema to return.

        Returns:
          TestSQLiteSchemaExtractor: extractor.
        """
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = self._CreateArtifactDefinitionsFile(temporary_directory)

            with self.assertLogs(level="WARNING"):
                return TestSQLiteSchemaExtractor(path, schema=schema)

    def testInitialize(self):
        """Tests the __init__ function."""
        test_extractor = schema_extractor.SQLiteSchemaExtractor(
            self._ARTIFACT_DEFINITIONS_PATH
        )
        self.assertIsNotNone(test_extractor)

    def testInitializeWithDefinitions(self):
        """Tests the __init__ function with a definitions file and directory."""
        with tempfile.TemporaryDirectory() as temporary_directory:
            file_path = self._CreateArtifactDefinitionsFile(temporary_directory)

            for path in (file_path, temporary_directory):
                with self.assertLogs(level="WARNING") as log_context:
                    test_extractor = schema_extractor.SQLiteSchemaExtractor(path)

                self.assertEqual(
                    sorted(test_extractor._known_database_definitions),
                    [
                        "chromium_Cookies",
                        "chromium_Favicons",
                        "chromium_History",
                        "chromium_Login_Data",
                    ],
                )
                self.assertIn(
                    "WARNING:root:Unknown artifact definition: "
                    "ChromiumBasedBrowsersWebDataDatabaseFile",
                    log_context.output,
                )

    def testInitializeWithoutDefinitions(self):
        """Tests the __init__ function without artifact definitions."""
        with tempfile.TemporaryDirectory() as temporary_directory:
            missing_path = os.path.join(temporary_directory, "bogus")

            for path in (None, missing_path):
                with self.assertLogs(level="WARNING"):
                    test_extractor = schema_extractor.SQLiteSchemaExtractor(path)

                self.assertEqual(test_extractor._known_database_definitions, {})

    def testCheckSignature(self):
        """Tests the _CheckSignature function."""
        test_extractor = schema_extractor.SQLiteSchemaExtractor(
            self._ARTIFACT_DEFINITIONS_PATH
        )

        file_object = io.BytesIO(b"SQLite format 3\x00")
        result = test_extractor._CheckSignature(file_object)
        self.assertTrue(result)

        file_object = io.BytesIO(b"\xff" * 16)
        result = test_extractor._CheckSignature(file_object)
        self.assertFalse(result)

        # The signature is read from the start of the file.
        file_object = io.BytesIO(b"SQLite format 3\x00")
        file_object.seek(8, os.SEEK_SET)
        result = test_extractor._CheckSignature(file_object)
        self.assertTrue(result)

        result = test_extractor._CheckSignature(None)
        self.assertFalse(result)

    def testFormatSchemaAsText(self):
        """Tests the _FormatSchemaAsText function."""
        test_extractor = self._CreateExtractor()

        schema = {
            "b": "CREATE TABLE b (name TEXT)",
            "a": (
                "CREATE TABLE a (\n\tidentifier INTEGER PRIMARY KEY,\n\tvalue TEXT "
                "DEFAULT 'none', other_value BLOB)"
            ),
        }
        output_text = test_extractor._FormatSchemaAsText(schema)
        lines = output_text.split("\n")

        self.assertEqual(len(lines), 5)
        self.assertEqual(
            lines[:4],
            [
                "      'a': (",
                (
                    "          'CREATE TABLE a ( identifier INTEGER PRIMARY KEY, "
                    "value TEXT '"
                ),
                "          'DEFAULT \\'none\\', other_value BLOB)'),",
                "      'b': (",
            ],
        )
        # The closing brackets of the last table are not checked.
        prefix = "          'CREATE TABLE b (name TEXT)'"
        self.assertTrue(lines[4].startswith(prefix))

        output_text = test_extractor._FormatSchemaAsText({})
        self.assertEqual(output_text, "")

    def testFormatSchemaAsYAML(self):
        """Tests the _FormatSchemaAsYAML function."""
        test_extractor = self._CreateExtractor()

        schema = {
            "single": "CREATE TABLE 'single' ('first' TEXT)",
            "double": 'CREATE TABLE "double" ("second" INTEGER, untyped)',
            "backtick": "CREATE TABLE `backtick` (`third` BLOB)",
            "bracket": "CREATE TABLE [bracket] ([fourth] REAL)",
            "plain": "CREATE TABLE plain(\n  -- A comment.\n  fifth\tTEXT NOT NULL)",
            "virtual": "CREATE VIRTUAL TABLE virtual USING fts3(content)",
        }
        output_text = test_extractor._FormatSchemaAsYAML(schema)

        expected_output_text = "\n".join(
            [
                "# SQLite-kb database schema.",
                "---",
                "table: backtick",
                "columns:",
                "- name: third",
                "  value_type: BLOB",
                "---",
                "table: bracket",
                "columns:",
                "- name: fourth",
                "  value_type: REAL",
                "---",
                "table: double",
                "columns:",
                "- name: second",
                "  value_type: INTEGER",
                "- name: untyped",
                "---",
                "table: plain",
                "columns:",
                "- name: fifth",
                "  value_type: TEXT",
                "---",
                "table: single",
                "columns:",
                "- name: first",
                "  value_type: TEXT",
                "",
            ]
        )
        self.assertEqual(output_text, expected_output_text)

    def testFormatSchemaAsYAMLWithTableConstraints(self):
        """Tests the _FormatSchemaAsYAML function with table constraints."""
        test_extractor = self._CreateExtractor()

        expected_output_text = "\n".join(
            [
                "# SQLite-kb database schema.",
                "---",
                "table: t",
                "columns:",
                "- name: a",
                "  value_type: TEXT",
                "",
            ]
        )

        for constraint in (
            "CONSTRAINT c UNIQUE (a)",
            "UNIQUE (a)",
            "PRIMARY KEY (a)",
        ):
            schema = {"t": f"CREATE TABLE t (a TEXT, {constraint:s})"}
            output_text = test_extractor._FormatSchemaAsYAML(schema)
            self.assertEqual(output_text, expected_output_text)

    def testFormatSchemaAsYAMLWithUnsupportedQuery(self):
        """Tests the _FormatSchemaAsYAML function with unsupported queries."""
        test_extractor = self._CreateExtractor()

        for query in (
            "DROP TABLE t (a)",
            "CREATE INDEX t (a)",
            "CREATE TABLE u (a)",
            'CREATE TABLE "u" (a)',
            "CREATE TABLE t AS (a)",
        ):
            with self.assertRaisesRegex(RuntimeError, "Unsupported query"):
                test_extractor._FormatSchemaAsYAML({"t": query})

        with self.assertRaisesRegex(RuntimeError, "Column: a already defined"):
            test_extractor._FormatSchemaAsYAML({"t": "CREATE TABLE t (a, [a] TEXT)"})

    def testGetDatabaseIdentifier(self):
        """Tests the _GetDatabaseIdentifier function."""
        test_extractor = self._CreateExtractor()

        for path_segments, expected_identifier in (
            # The parameter and the segments before it are ignored.
            (["", "home", "user", "PROFILE", "cookies"], "chromium_Cookies"),
            (["Profile", "Cookies"], "chromium_Cookies"),
            # The wildcard matches any path segment.
            (["", "data", "anything", "Favicons"], "chromium_Favicons"),
            (["", "x", "", "History"], "chromium_History"),
            (["", "Other", "Cookies"], None),
            (["", "Profile", "Bogus"], None),
            # Fewer path segments than the source path.
            (["Cookies"], None),
        ):
            database_identifier = test_extractor._GetDatabaseIdentifier(path_segments)
            self.assertEqual(database_identifier, expected_identifier, path_segments)

    def testGetDatabaseSchema(self):
        """Tests the _GetDatabaseSchema function."""
        test_extractor = self._CreateExtractor()

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = os.path.join(temporary_directory, "test.db")
            self._CreateDatabaseFile(
                path,
                [
                    "CREATE TABLE a (identifier INTEGER PRIMARY KEY AUTOINCREMENT)",
                    "CREATE TABLE xp_proc (value TEXT)",
                    "CREATE TABLE b (name TEXT)",
                    "CREATE INDEX b_index ON b (name)",
                    "CREATE VIEW c AS SELECT name FROM b",
                ],
            )
            schema = test_extractor._GetDatabaseSchema(path)

        self.assertEqual(
            schema,
            {
                "a": "CREATE TABLE a (identifier INTEGER PRIMARY KEY AUTOINCREMENT)",
                "b": "CREATE TABLE b (name TEXT)",
            },
        )

    def testGetDatabaseSchemaWithDamagedFile(self):
        """Tests the _GetDatabaseSchema function with a damaged file."""
        test_extractor = self._CreateExtractor()

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = os.path.join(temporary_directory, "test.db")
            with open(path, "wb") as file_object:
                file_object.write(b"SQLite format 3\x00" + b"\xff" * 4080)

            with self.assertLogs(level="ERROR") as log_context:
                schema = test_extractor._GetDatabaseSchema(path)

        self.assertIsNone(schema)
        self.assertEqual(len(log_context.output), 1)
        self.assertIn("Unable to query schema with error:", log_context.output[0])

    # SQLite cannot open a NamedTemporaryFile that is still open on Windows.
    @unittest.skipIf(sys.platform == "win32", "temporary file cannot be reopened")
    def testGetDatabaseSchemaFromFileObject(self):
        """Tests the _GetDatabaseSchemaFromFileObject function."""
        test_extractor = TestSmallBufferSQLiteSchemaExtractor(
            self._ARTIFACT_DEFINITIONS_PATH
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = os.path.join(temporary_directory, "test.db")
            # The database is read in two parts that are both larger than the
            # write buffer of a file.
            self._CreateDatabaseFile(
                path,
                [
                    "CREATE TABLE a (data BLOB)",
                    "INSERT INTO a VALUES (zeroblob(2097152))",
                    "CREATE TABLE b (name TEXT)",
                ],
            )
            with open(path, "rb") as file_object:
                file_data = file_object.read()

        file_object = io.BytesIO(file_data)
        file_object.seek(100, os.SEEK_SET)
        schema = test_extractor._GetDatabaseSchemaFromFileObject(file_object)

        self.assertEqual(
            schema,
            {"a": "CREATE TABLE a (data BLOB)", "b": "CREATE TABLE b (name TEXT)"},
        )

    def testGetDisplayPath(self):
        """Tests the GetDisplayPath function."""
        test_extractor = self._CreateExtractor()

        display_path = test_extractor.GetDisplayPath(["", "tmp", "a\x01b"])
        self.assertEqual(display_path, "/tmp/a\\x01b")

        display_path = test_extractor.GetDisplayPath(
            ["", "file"], data_stream_name="s\x02"
        )
        self.assertEqual(display_path, "/file:s\\x02")

        display_path = test_extractor.GetDisplayPath([""])
        self.assertEqual(display_path, "/")

    def testExtractSchemas(self):
        """Tests the ExtractSchemas function."""
        test_extractor = self._CreateExtractor(schema=self._TEST_SCHEMA)
        signature = b"SQLite format 3\x00"

        with tempfile.TemporaryDirectory() as temporary_directory:
            os.mkdir(os.path.join(temporary_directory, "Profile"))

            for path_segments, data in (
                (["Profile", "Cookies"], signature),
                (["unknown.db"], signature + b"data"),
                (["short.db"], signature[:15]),
                (["other.bin"], b"\xff" * 32),
            ):
                path = os.path.join(temporary_directory, *path_segments)
                with open(path, "wb") as file_object:
                    file_object.write(data)

            with self.assertLogs(level="WARNING") as log_context:
                results = list(test_extractor.ExtractSchemas(temporary_directory))

        self.assertEqual(
            sorted(results),
            [
                ("chromium_Cookies", self._TEST_SCHEMA),
                ("unknown.db", self._TEST_SCHEMA),
            ],
        )
        self.assertEqual(
            sorted(test_extractor.file_data), [signature, signature + b"data"]
        )
        self.assertEqual(len(log_context.output), 1)
        self.assertIn(
            "Unable to determine known database identifier of file: ",
            log_context.output[0],
        )
        self.assertTrue(log_context.output[0].endswith("/unknown.db"))

    def testExtractSchemasWithoutSchema(self):
        """Tests the ExtractSchemas function when the schema cannot be read."""
        test_extractor = self._CreateExtractor(schema=None)

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = os.path.join(temporary_directory, "damaged.db")
            with open(path, "wb") as file_object:
                file_object.write(b"SQLite format 3\x00")

            with self.assertLogs(level="WARNING") as log_context:
                results = list(test_extractor.ExtractSchemas(path))

        self.assertEqual(results, [])
        self.assertEqual(len(log_context.output), 1)
        self.assertIn(
            "Unable to determine schema from database file: ", log_context.output[0]
        )
        self.assertTrue(log_context.output[0].endswith("/damaged.db"))

    def testExtractSchemasWithoutFileSystem(self):
        """Tests the ExtractSchemas function on an image without file systems."""
        test_extractor = self._CreateExtractor()

        # A 64 KiB storage media image with a master boot record (MBR) that
        # contains two Linux partitions without a file system.
        data = bytearray(64 * 1024)
        data[446:462] = (
            b"\x00\x00\x02\x00\x83\x00\x20\x00\x01\x00\x00\x00\x1f\x00\x00\x00"
        )
        data[462:478] = (
            b"\x00\x00\x21\x00\x83\x00\x3f\x00\x20\x00\x00\x00\x1f\x00\x00\x00"
        )
        data[510:512] = b"\x55\xaa"

        options = dfvfs_volume_scanner.VolumeScannerOptions()
        options.partitions = ["all"]

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = os.path.join(temporary_directory, "image.raw")
            with open(path, "wb") as file_object:
                file_object.write(data)

            with self.assertLogs(level="WARNING") as log_context:
                results = list(test_extractor.ExtractSchemas(path, options=options))

            # Without options the mediator determines which partition is used.
            mediator = TestVolumeScannerMediator()
            mediator_extractor = schema_extractor.SQLiteSchemaExtractor(
                self._ARTIFACT_DEFINITIONS_PATH, mediator=mediator
            )
            with self.assertLogs(level="WARNING"):
                mediator_results = list(mediator_extractor.ExtractSchemas(path))

            # Without options and mediator it is not defined which partition
            # should be used.
            with self.assertRaises(dfvfs_errors.ScannerError):
                list(test_extractor.ExtractSchemas(path))

        self.assertEqual(mediator_results, [])
        self.assertEqual(mediator.volume_identifiers, ["p1", "p2"])
        self.assertEqual(results, [])
        self.assertEqual(
            log_context.output,
            [
                "WARNING:root:Unable to determine base path specifications from: "
                f"{path:s}"
            ],
        )

    def testExtractSchemasWithMissingSource(self):
        """Tests the ExtractSchemas function with a source that does not exist."""
        test_extractor = self._CreateExtractor()

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = os.path.join(temporary_directory, "bogus")

            with self.assertRaises(dfvfs_errors.ScannerError):
                list(test_extractor.ExtractSchemas(path))

    def testFormatSchema(self):
        """Tests the FormatSchema function."""
        test_extractor = self._CreateExtractor()

        output_text = test_extractor.FormatSchema(self._TEST_SCHEMA, "text")
        self.assertTrue(output_text.startswith("      'b': (\n"))

        output_text = test_extractor.FormatSchema(self._TEST_SCHEMA, "yaml")
        self.assertEqual(
            output_text,
            "# SQLite-kb database schema.\n---\ntable: b\ncolumns:\n"
            "- name: name\n  value_type: TEXT\n",
        )

        with self.assertRaisesRegex(RuntimeError, "Unsupported output format: xml"):
            test_extractor.FormatSchema(self._TEST_SCHEMA, "xml")


if __name__ == "__main__":
    unittest.main()

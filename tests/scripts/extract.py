#!/usr/bin/env python3
"""Tests for the script to extract the schema of SQLite database files."""

import contextlib
import io
import logging
import os
import runpy
import sys
import tempfile
import unittest

import artifacts

from dfvfs.lib import errors as dfvfs_errors

from sqliterc import schema_extractor
from sqliterc.scripts import extract

from tests import test_lib


class TestSQLiteSchemaExtractor:
    """SQLite database file schema extractor that records calls.

    Attributes:
      artifact_definitions (str): artifact definitions path.
      exception (BaseException): exception raised while extracting schemas.
      mediator (dfvfs.VolumeScannerMediator): volume scanner mediator.
      options (dfvfs.VolumeScannerOptions): volume scanner options.
      results (list[tuple[str, dict[str, str]]]): database identifiers and
          schemas to yield.
      source (str): source path.
    """

    def __init__(self, results, exception=None):
        """Initializes a test schema extractor.

        Args:
          results (list[tuple[str, dict[str, str]]]): database identifiers and
              schemas to yield.
          exception (Optional[BaseException]): exception to raise while
              extracting schemas.
        """
        super().__init__()
        self.artifact_definitions = None
        self.exception = exception
        self.mediator = None
        self.options = None
        self.results = results
        self.source = None

    def __call__(self, artifact_definitions, mediator=None):
        """Takes the place of the schema extractor initializer.

        Args:
          artifact_definitions (str): artifact definitions path.
          mediator (Optional[dfvfs.VolumeScannerMediator]): volume scanner
              mediator.

        Returns:
          TestSQLiteSchemaExtractor: this object.
        """
        self.artifact_definitions = artifact_definitions
        self.mediator = mediator
        return self

    def ExtractSchemas(self, path, options=None):
        """Yields the predefined results.

        Args:
          path (str): source path.
          options (Optional[dfvfs.VolumeScannerOptions]): volume scanner options.

        Yields:
          tuple[str, dict[str, str]]: database identifier and schema.

        Raises:
          BaseException: the predefined exception.
        """
        self.source = path
        self.options = options

        yield from self.results

        if self.exception:
            raise self.exception

    def FormatSchema(self, schema, output_format):
        """Formats a schema.

        Args:
          schema (dict[str, str]): schema as an SQL query per table name.
          output_format (str): output format.

        Returns:
          str: formatted schema.
        """
        table_names = ",".join(sorted(schema))
        return f"{output_format:s}:{table_names:s}\n"


class ExtractScriptTest(test_lib.BaseTestCase):
    """Tests for the script to extract SQLite database schemas."""

    def _RunMain(self, arguments, test_extractor, artifacts_path=None):
        """Runs the Main function with a test schema extractor.

        Args:
          arguments (list[str]): command line arguments.
          test_extractor (TestSQLiteSchemaExtractor): test schema extractor.
          artifacts_path (Optional[str]): path to use as the location of the
              artifacts package, where None represents the actual location.

        Returns:
          tuple[int, str, str]: exit code, standard output and standard error.
        """
        original_argv = sys.argv
        original_artifacts_file = artifacts.__file__
        original_extractor_class = schema_extractor.SQLiteSchemaExtractor
        root_logger = logging.getLogger()
        original_handlers = list(root_logger.handlers)
        original_level = root_logger.level

        stdout = io.StringIO()
        stderr = io.StringIO()
        try:
            sys.argv = ["extract.py"] + arguments
            schema_extractor.SQLiteSchemaExtractor = test_extractor
            if artifacts_path:
                artifacts.__file__ = os.path.join(artifacts_path, "__init__.py")

            with contextlib.redirect_stdout(stdout):
                with contextlib.redirect_stderr(stderr):
                    exit_code = extract.Main()

        finally:
            sys.argv = original_argv
            artifacts.__file__ = original_artifacts_file
            schema_extractor.SQLiteSchemaExtractor = original_extractor_class
            root_logger.handlers = original_handlers
            root_logger.setLevel(original_level)

        return exit_code, stdout.getvalue(), stderr.getvalue()

    def _ReadOutputFiles(self, path):
        """Reads the files in an output directory.

        Args:
          path (str): path of the output directory.

        Returns:
          dict[str, str]: content per file name.
        """
        output_files = {}
        for filename in os.listdir(path):
            file_path = os.path.join(path, filename)
            with open(file_path, "r", encoding="utf-8") as file_object:
                output_files[filename] = file_object.read()

        return output_files

    def testMainWithoutSource(self):
        """Tests the Main function without a source."""
        test_extractor = TestSQLiteSchemaExtractor([])

        exit_code, output, _ = self._RunMain([], test_extractor)

        self.assertEqual(exit_code, 1)
        self.assertTrue(output.startswith("Source value is missing.\n\n"))
        self.assertIn("usage: ", output)
        self.assertIsNone(test_extractor.source)

    def testMainWithOutputToStandardOutput(self):
        """Tests the Main function with output to standard output."""
        test_extractor = TestSQLiteSchemaExtractor(
            [("first", {"a": "query"}), ("empty", {}), ("second", {"b": "query"})]
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            definitions_path = os.path.join(temporary_directory, "data")
            os.mkdir(definitions_path)

            exit_code, output, _ = self._RunMain(
                ["--partitions", "1", "image.raw"],
                test_extractor,
                artifacts_path=temporary_directory,
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(output, "yaml:a\n\nyaml:b\n\n")
        self.assertEqual(test_extractor.artifact_definitions, definitions_path)
        self.assertEqual(test_extractor.source, "image.raw")
        self.assertIsNotNone(test_extractor.mediator)
        self.assertEqual(test_extractor.options.partitions, [1])

    def testMainWithOutputDirectory(self):
        """Tests the Main function with an output directory."""
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_path = os.path.join(temporary_directory, "output")
            arguments = [
                "--artifact-definitions",
                "definitions",
                "--format",
                "text",
                "--output",
                output_path,
                "source",
            ]

            test_extractor = TestSQLiteSchemaExtractor([("database", {"a": "query"})])
            exit_code, output, _ = self._RunMain(arguments, test_extractor)

            self.assertEqual(exit_code, 0)
            self.assertEqual(output, "")
            self.assertEqual(test_extractor.artifact_definitions, "definitions")
            self.assertEqual(
                self._ReadOutputFiles(output_path), {"database.1.text": "text:a\n"}
            )

            # A different schema is written to a new file and the same schema
            # is not written again.
            test_extractor = TestSQLiteSchemaExtractor(
                [
                    ("database", {"b": "query"}),
                    ("database", {"a": "query"}),
                    ("database", {"b": "query"}),
                ]
            )
            exit_code, _, _ = self._RunMain(arguments, test_extractor)

            self.assertEqual(exit_code, 0)
            self.assertEqual(
                self._ReadOutputFiles(output_path),
                {"database.1.text": "text:a\n", "database.2.text": "text:b\n"},
            )

    def testMainWithExistingOutputFile(self):
        """Tests the Main function when an output file has the same content."""
        test_extractor = TestSQLiteSchemaExtractor([("database", {"a": "query"})])

        with tempfile.TemporaryDirectory() as temporary_directory:
            # Windows line endings are used to detect if the file is rewritten.
            path = os.path.join(temporary_directory, "database.1.yaml")
            with open(path, "wb") as file_object:
                file_object.write(b"yaml:a\r\n")

            exit_code, _, _ = self._RunMain(
                ["--output", temporary_directory, "source"], test_extractor
            )

            self.assertEqual(os.listdir(temporary_directory), ["database.1.yaml"])
            with open(path, "rb") as file_object:
                self.assertEqual(file_object.read(), b"yaml:a\r\n")

        self.assertEqual(exit_code, 0)

    def testMainWithOutputNotADirectory(self):
        """Tests the Main function with an output that is not a directory."""
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_path = os.path.join(temporary_directory, "output")
            with open(output_path, "wb"):
                pass

            test_extractor = TestSQLiteSchemaExtractor([])
            exit_code, output, _ = self._RunMain(
                ["--output", output_path, "source"], test_extractor
            )

        self.assertEqual(exit_code, 1)
        self.assertEqual(output, f"{output_path:s} must be a directory\n\n")
        self.assertIsNone(test_extractor.source)

    def testMainWithScannerError(self):
        """Tests the Main function when the source cannot be scanned."""
        test_extractor = TestSQLiteSchemaExtractor(
            [], exception=dfvfs_errors.ScannerError("unsupported source")
        )

        exit_code, output, error_output = self._RunMain(["source"], test_extractor)

        self.assertEqual(exit_code, 1)
        self.assertEqual(output, "\n")
        self.assertEqual(error_output, "[ERROR] unsupported source\n")

    def testMainWithKeyboardInterrupt(self):
        """Tests the Main function when interrupted by the user."""
        test_extractor = TestSQLiteSchemaExtractor([], exception=KeyboardInterrupt())

        exit_code, output, error_output = self._RunMain(["source"], test_extractor)

        self.assertEqual(exit_code, 1)
        self.assertEqual(output, "\n")
        self.assertEqual(error_output, "Aborted by user.\n")

    # The system-wide location cannot be redirected by the test.
    @unittest.skipIf(
        os.path.exists(os.path.join("/", "usr", "share", "artifacts")),
        "system-wide artifact definitions are installed",
    )
    def testMainWithoutArtifactDefinitions(self):
        """Tests the Main function without artifact definitions."""
        test_extractor = TestSQLiteSchemaExtractor([])

        with tempfile.TemporaryDirectory() as temporary_directory:
            exit_code, output, _ = self._RunMain(
                ["source"], test_extractor, artifacts_path=temporary_directory
            )

        self.assertEqual(exit_code, 1)
        self.assertTrue(
            output.startswith("Path to artifact definitions is missing.\n\n")
        )
        self.assertIn("usage: ", output)
        self.assertIsNone(test_extractor.source)

    def testEntryPoint(self):
        """Tests running the module as a script."""
        original_argv = sys.argv
        stdout = io.StringIO()
        try:
            sys.argv = ["extract.py"]
            with contextlib.redirect_stdout(stdout):
                with self.assertRaises(SystemExit) as context:
                    runpy.run_path(extract.__file__, run_name="__main__")

        finally:
            sys.argv = original_argv

        self.assertEqual(context.exception.code, 1)
        self.assertTrue(stdout.getvalue().startswith("Source value is missing.\n"))


if __name__ == "__main__":
    unittest.main()

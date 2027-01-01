"""Functions and classes for testing."""

import contextlib
import os
import sqlite3
import unittest


class BaseTestCase(unittest.TestCase):
    """The base test case."""

    _TEST_DATA_PATH = os.path.join(os.getcwd(), "test_data")

    # Show full diff results, part of TestCase so does not follow our naming
    # conventions.
    maxDiff = None

    def _CreateDatabaseFile(self, path, statements):
        """Creates a SQLite database file.

        Args:
          path (str): path of the database file.
          statements (list[str]): SQL statements to execute.
        """
        with contextlib.closing(sqlite3.connect(path)) as database:
            for statement in statements:
                database.execute(statement)

            database.commit()

    def _GetTestFilePath(self, path_segments):
        """Retrieves the path of a test file relative to the test data directory.

        Args:
          path_segments (list[str]): path segments inside the test data directory.

        Returns:
          str: path of the test file.
        """
        # Note that we need to pass the individual path segments to os.path.join
        # and not a list.
        return os.path.join(self._TEST_DATA_PATH, *path_segments)

    def _SkipIfPathNotExists(self, path):
        """Skips the test if the path does not exist.

        Args:
          path (str): path of a test file.

        Raises:
          SkipTest: if the path path does not exist and the test should be skipped.
        """
        if not os.path.exists(path):
            filename = os.path.basename(path)
            raise unittest.SkipTest(f"missing test file: {filename:s}")

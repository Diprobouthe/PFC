"""Reset PostgreSQL pools when Django's test runner switches database names.

Only selected when pooling is enabled; never used by the application server.
Django 5.2 pools are keyed by alias, not database name.
"""
from unittest.mock import patch

from django.db import connections
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.backends.postgresql.creation import DatabaseCreation
from django.test.runner import DiscoverRunner


class PoolIsolationRunner(DiscoverRunner):
    def run_tests(self, *args, **kwargs):
        original_create = DatabaseCreation._create_test_db
        original_destroy = DatabaseCreation._destroy_test_db
        original_connect = DatabaseWrapper.get_new_connection

        def reset(wrapper):
            wrapper.close()
            wrapper.close_pool()

        def create(creation, *args, **kwargs):
            result = original_create(creation, *args, **kwargs)
            reset(creation.connection)
            return result

        def destroy(creation, *args, **kwargs):
            reset(creation.connection)
            return original_destroy(creation, *args, **kwargs)

        def connect(wrapper, params):
            conn = original_connect(wrapper, params)
            expected = wrapper.settings_dict["NAME"]
            if expected is not None and conn.info.dbname != expected:
                raise AssertionError(
                    f"Test database mismatch: {expected} != {conn.info.dbname}"
                )
            return conn

        with (
            patch.object(DatabaseCreation, "_create_test_db", create),
            patch.object(DatabaseCreation, "_destroy_test_db", destroy),
            patch.object(DatabaseWrapper, "get_new_connection", connect),
        ):
            return super().run_tests(*args, **kwargs)

    def setup_databases(self, **kwargs):
        result = super().setup_databases(**kwargs)
        with connections["default"].cursor() as cursor:
            cursor.execute("SELECT current_database()")
            actual = cursor.fetchone()[0]
        expected = connections["default"].settings_dict["NAME"]
        if actual != expected:
            raise AssertionError(f"Test database mismatch: {expected} != {actual}")
        print("POOL_TEST_DATABASE", expected, actual, flush=True)
        return result

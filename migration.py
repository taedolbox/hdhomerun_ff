# -*- coding: utf-8 -*-
"""One-time migration from the old ``hdhomerun_ff`` plugin database.

The plugin was renamed from ``hdhomerun_ff`` to ``hdhomerun`` so the install
folder, FF blueprint and settings DB share a single name.  Existing installs
keep their device profile, scanned channels, groups and EPG settings by
copying the old DB once (guarded by a marker row).  Channel/device rows use
``hdhomerun_local_*`` tables so they never collide with the official
flaskfarm ``hdhomerun`` plugin's ``hdhomerun_channel`` table.
"""
from __future__ import annotations

import os
import sqlite3

MARKER_KEY = 'hdhomerun_migration_version'
MARKER_VERSION = '1'

SETTING_TABLE = 'hdhomerun_setting'
OLD_SETTING_TABLE = 'hdhomerun_ff_setting'
OLD_TO_NEW_TABLES = {
    'hdhomerun_ff_channel': 'hdhomerun_local_channel',
    'hdhomerun_ff_device': 'hdhomerun_local_device',
    'hdhomerun_ff_group_rules': 'hdhomerun_group_rules',
    'hdhomerun_ff_group_profile': 'hdhomerun_group_profile',
}

SETTING_DDL = (
    'CREATE TABLE IF NOT EXISTS hdhomerun_setting ('
    'id INTEGER NOT NULL PRIMARY KEY, '
    'key VARCHAR NOT NULL UNIQUE, '
    'value VARCHAR NOT NULL)'
)


def _tables(connection):
    return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _columns(connection, table):
    return [row[1] for row in connection.execute('PRAGMA table_info("%s")' % table)]


def _copy_table(source, target, old_table, new_table):
    if old_table not in _tables(source) or new_table not in _tables(target):
        return 0
    old_columns = set(_columns(source, old_table))
    columns = [column for column in _columns(target, new_table) if column in old_columns]
    if not columns:
        return 0
    rows = source.execute(
        'SELECT %s FROM "%s"' % (', '.join('"%s"' % column for column in columns), old_table)
    ).fetchall()
    if not rows:
        return 0
    target.executemany(
        'INSERT OR REPLACE INTO "%s" (%s) VALUES (%s)' % (
            new_table,
            ', '.join('"%s"' % column for column in columns),
            ', '.join('?' * len(columns)),
        ),
        rows,
    )
    return len(rows)


def migrate_legacy(new_path=None, old_path=None, setting_get=None, setting_set=None):
    """Copy the old hdhomerun_ff DB once.

    ``setting_get``/``setting_set`` should be ``P.ModelSetting.get``/``set`` so
    FF's ORM session (which already wrote defaults) sees the migrated values.
    Returns a summary dict, or an empty dict when there is nothing to migrate.
    """
    from .model import ChannelStore, default_db_path, legacy_db_path

    old_path = old_path or legacy_db_path()
    new_path = new_path or default_db_path()
    if os.path.abspath(old_path) == os.path.abspath(new_path) or not os.path.isfile(old_path):
        return {}

    if setting_get is not None and setting_get(MARKER_KEY):
        return {}

    # Create the new schema first so the copy always has a destination.
    ChannelStore(new_path).init_db()
    summary = {}
    source = sqlite3.connect(old_path)
    try:
        if old_path != new_path:
            settings = []
            if OLD_SETTING_TABLE in _tables(source):
                settings = [
                    (str(key), '' if value is None else str(value))
                    for key, value in source.execute(
                        'SELECT key, value FROM "%s"' % OLD_SETTING_TABLE
                    ).fetchall()
                ]

            target = sqlite3.connect(new_path)
            try:
                target.execute(SETTING_DDL)
                for old_table, new_table in OLD_TO_NEW_TABLES.items():
                    summary[new_table] = _copy_table(source, target, old_table, new_table)
                target.commit()
            finally:
                target.close()

            if setting_set is not None:
                for key, value in settings:
                    setting_set(key, value)
                setting_set(MARKER_KEY, MARKER_VERSION)
            else:
                target = sqlite3.connect(new_path)
                try:
                    target.execute(SETTING_DDL)
                    target.executemany(
                        'INSERT OR REPLACE INTO hdhomerun_setting (key, value) VALUES (?, ?)',
                        [*settings, (MARKER_KEY, MARKER_VERSION)],
                    )
                    target.commit()
                finally:
                    target.close()
            if settings:
                summary[SETTING_TABLE] = len(settings)
    finally:
        source.close()
    return summary

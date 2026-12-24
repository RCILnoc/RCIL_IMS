from django.apps import AppConfig


def _configure_sqlite_pragmas(sender, connection, **kwargs):
    """Enable WAL journal mode on file-backed SQLite databases for better concurrency."""
    if connection.vendor != 'sqlite':
        return
    db_name = str(connection.settings_dict.get('NAME', ''))
    if ':memory:' in db_name or 'mode=memory' in db_name:
        return
    with connection.cursor() as cursor:
        cursor.execute('PRAGMA journal_mode=WAL;')
        cursor.execute('PRAGMA synchronous=NORMAL;')
        cursor.execute('PRAGMA busy_timeout=20000;')


class AccountsConfig(AppConfig):
    name = 'accounts'

    def ready(self):
        from django.db.backends.signals import connection_created
        from .backup_scheduler import start_weekly_backup_scheduler

        connection_created.connect(
            _configure_sqlite_pragmas,
            dispatch_uid='accounts.configure_sqlite_pragmas',
        )
        start_weekly_backup_scheduler()

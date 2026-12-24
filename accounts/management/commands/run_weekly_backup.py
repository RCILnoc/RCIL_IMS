"""Create a verified daily, weekly, monthly, or manual backup snapshot of database, media, and .env."""

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from accounts.backup_service import create_backup, run_scheduled_weekly_backup_if_due


class Command(BaseCommand):
    help = 'Run an integrity-verified backup of MPLS NOC IMS database, media, and .env configuration.'
    requires_migrations_checks = False
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument(
            '--type',
            choices=['DAILY', 'WEEKLY', 'MONTHLY', 'MANUAL'],
            default='WEEKLY',
            help='Snapshot type prefix and GFS retention tier (default: WEEKLY).',
        )
        parser.add_argument(
            '--if-due',
            action='store_true',
            help='Only create a weekly backup if the configured weekly window is currently due.',
        )
        parser.add_argument(
            '--gfs-auto',
            action='store_true',
            help='Run daily backup (keep 30), plus weekly on Sunday (keep 12) and monthly on day 1 (keep 12).',
        )
        parser.add_argument(
            '--backup-root',
            default='',
            help='Override target backup folder (defaults to settings.BACKUP_ROOT).',
        )
        parser.add_argument(
            '--keep',
            type=int,
            default=None,
            help='Override number of backups to retain for the chosen tier.',
        )

    def handle(self, *args, **options):
        backup_root = options['backup_root'].strip() or None
        try:
            if options['gfs_auto']:
                now_local = timezone.localtime()
                tiers = ['DAILY']
                if now_local.weekday() == 6:  # Sunday
                    tiers.append('WEEKLY')
                if now_local.day == 1:
                    tiers.append('MONTHLY')
                results = []
                for tier in tiers:
                    res = create_backup(
                        backup_type=tier,
                        backup_root=backup_root,
                        created_by='gfs-scheduler',
                        notes=f'Automated GFS {tier.lower()} PostgreSQL/IMS backup',
                        now=now_local,
                    )
                    results.append(res)
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"Backup verified: {res['backup_id']} ({res['db_engine']}, "
                            f"{res['db_size_bytes']} bytes, encrypted={res.get('encrypted')}) -> {res['path']}"
                        )
                    )
                return

            if options['if_due']:
                result = run_scheduled_weekly_backup_if_due(backup_root=backup_root)
                if result is None:
                    self.stdout.write('Weekly backup is not due yet; skipped.')
                    return
            else:
                result = create_backup(
                    backup_type=options['type'],
                    backup_root=backup_root,
                    keep_count=options['keep'],
                    created_by='cli',
                    notes='Created via manage.py run_weekly_backup',
                )
        except ValidationError as exc:
            raise CommandError('; '.join(exc.messages)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"Backup verified: {result['backup_id']} "
                f"({result['db_engine']}, {result['db_size_bytes']} bytes) -> {result['path']}"
            )
        )

"""List or restore MPLS NOC IMS database and media from a backup snapshot."""

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from accounts.backup_service import list_backups, restore_backup


class Command(BaseCommand):
    help = 'List available backups or restore database and media from a snapshot/zip/sqlite3 file.'
    requires_migrations_checks = False
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument(
            'source',
            nargs='?',
            default='',
            help='Snapshot ID (e.g. weekly_2026-12-09_161045), "latest", or path to .zip/.sqlite3/folder.',
        )
        parser.add_argument(
            '--list',
            action='store_true',
            help='List available backups and exit without restoring.',
        )
        parser.add_argument(
            '--yes',
            action='store_true',
            help='Skip interactive RESTORE confirmation prompt.',
        )
        parser.add_argument(
            '--no-safety-backup',
            action='store_true',
            help='Do not create an automatic pre-restore safety snapshot before overwriting current data.',
        )
        parser.add_argument(
            '--backup-root',
            default='',
            help='Override backup folder (defaults to settings.BACKUP_ROOT).',
        )

    def _print_snapshots(self, snapshots):
        if not snapshots:
            self.stdout.write(self.style.WARNING('No backup snapshots found.'))
            return
        self.stdout.write('')
        self.stdout.write('Available Backups (newest first):')
        self.stdout.write('-' * 92)
        for idx, snap in enumerate(snapshots, start=1):
            counts = snap.get('record_counts') or {}
            summary = (
                f"Items={counts.get('items', '?')}, Users={counts.get('users', '?')}"
                if counts
                else 'Contents inside archive'
            )
            status = 'OK' if snap['integrity_ok'] else f"INVALID ({snap['integrity_message']})"
            size_kb = snap['total_size_bytes'] / 1024.0
            created = snap['created_at'].strftime('%Y-%m-%d %H:%M:%S')
            self.stdout.write(
                f"  [{idx}] {snap['id']:<30} {snap['backup_type']:<11} {created}  {size_kb:7.1f} KB  {status}  ({summary})"
            )
        self.stdout.write('-' * 92)

    def handle(self, *args, **options):
        backup_root = options['backup_root'].strip() or None
        snapshots = list_backups(backup_root=backup_root)

        if options['list']:
            self._print_snapshots(snapshots)
            return

        source = options['source'].strip()
        if not source:
            valid = [s for s in snapshots if s['integrity_ok']]
            self._print_snapshots(snapshots)
            if not valid:
                raise CommandError('No valid backup snapshots available to restore.')
            choice = input('\nEnter backup number to restore (press Enter for [1] latest, or q to cancel): ').strip()
            if choice.lower() in ('q', 'quit', 'exit'):
                self.stdout.write('Restore cancelled.')
                return
            if not choice:
                idx = 1
            else:
                try:
                    idx = int(choice)
                except ValueError as exc:
                    raise CommandError('Invalid selection.') from exc
            if idx < 1 or idx > len(snapshots):
                raise CommandError(f'Selection {idx} is out of range.')
            source = snapshots[idx - 1]['id']

        if not options['yes']:
            self.stdout.write(
                self.style.WARNING(
                    f'\nWARNING: This will replace the current database and media with backup "{source}".'
                )
            )
            if not options['no_safety_backup']:
                self.stdout.write('A pre-restore safety snapshot of current data will be saved first (if readable).')
            confirm = input('Type RESTORE to proceed: ').strip()
            if confirm != 'RESTORE':
                self.stdout.write('Restore cancelled (confirmation did not match RESTORE).')
                return

        try:
            result = restore_backup(
                source=source,
                backup_root=backup_root,
                create_safety_backup=not options['no_safety_backup'],
                restored_by='cli',
            )
        except ValidationError as exc:
            raise CommandError('; '.join(exc.messages)) from exc

        safety_msg = f" Safety backup saved as {result['safety_snapshot_id']}." if result['safety_snapshot_id'] else ''
        self.stdout.write(
            self.style.SUCCESS(
                f"Restore completed successfully from '{result['source']}'.{safety_msg}"
            )
        )

from django.core.management.base import BaseCommand, CommandError

from fiscal.backup import backup_file_path, create_fiscal_year_backup, create_full_backup
from fiscal.models import FiscalYear


class Command(BaseCommand):
    help = 'Create a full database backup, or a fiscal year backup with --fy 2082/83.'

    def add_arguments(self, parser):
        parser.add_argument('--fy', help='Fiscal year name, e.g. 2082/83')

    def handle(self, *args, **options):

        if options['fy']:
            fy = FiscalYear.objects.filter(name=options['fy']).first()
            if fy is None:
                raise CommandError(f"No fiscal year named {options['fy']}")
            record = create_fiscal_year_backup(fy, note='Command line backup')
        else:
            record = create_full_backup(note='Command line backup')

        self.stdout.write(self.style.SUCCESS(f'Backup written: {backup_file_path(record)}'))

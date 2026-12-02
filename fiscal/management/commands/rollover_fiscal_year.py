from django.core.management.base import BaseCommand

from fiscal.services import get_current_fiscal_year, reset_cache


class Command(BaseCommand):
    help = (
        'Make sure the current fiscal year is set, moving to the next year '
        '(with an automatic backup of the old one) if it has ended. '
        'Safe to run daily from Task Scheduler / cron.'
    )

    def handle(self, *args, **options):
        reset_cache()
        fy = get_current_fiscal_year()
        self.stdout.write(self.style.SUCCESS(
            f'Current fiscal year: {fy.name} ({fy.start_date} to {fy.end_date})'
        ))

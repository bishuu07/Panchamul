from django.core.exceptions import ValidationError

from .services import closed_year_for


def closed_period_message(fy):
    return (
        f'FY {fy.name} is closed. Entries dated between {fy.start_date} '
        f'and {fy.end_date} are locked.'
    )


class LockedPeriodMixin:
    """ModelForm mixin that keeps closed fiscal years read-only.

    Set ``locked_date_field`` to the model's business date field. The form
    rejects:
      * a date that falls inside a closed fiscal year, and
      * editing a record that is already dated inside a closed year
        (so it can't be moved out of a locked year by changing its date).
    """

    locked_date_field = None

    def clean(self):

        data = super().clean()
        field = self.locked_date_field

        if self.instance.pk:

            original = (
                type(self.instance).objects
                .filter(pk=self.instance.pk)
                .values_list(field, flat=True)
                .first()
            )

            fy = closed_year_for(original)

            if fy:
                raise ValidationError(
                    f'This record is dated {original}, in closed FY {fy.name}, '
                    f'so it can no longer be changed.'
                )

        fy = closed_year_for(data.get(field))

        if fy:
            self.add_error(field, closed_period_message(fy))

        return data

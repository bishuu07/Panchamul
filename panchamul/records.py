"""Helpers for deleting master records (customers, vehicles ...)."""

from django.contrib import messages
from django.db import transaction


def linked_records(obj):
    """Names of the kinds of records that point at ``obj``."""

    names = []

    for rel in obj._meta.related_objects:

        if not (rel.one_to_many or rel.one_to_one):
            continue

        exists = (
            rel.related_model._base_manager
            .filter(**{rel.field.name: obj})
            .exists()
        )

        if exists:
            names.append(str(rel.related_model._meta.verbose_name_plural))

    return names


def delete_or_deactivate(request, obj, label):
    """Delete ``obj`` if nothing refers to it. Otherwise keep it (so
    ledgers and reports stay complete) and mark it inactive."""

    used_by = linked_records(obj)

    if used_by:
        if getattr(obj, 'is_active', False):
            obj.is_active = False
            obj.save(update_fields=['is_active'])
        messages.warning(
            request,
            f'{label} is used in {", ".join(sorted(set(used_by)))}, so it was '
            f'marked inactive instead of deleted. Its history stays in the ledgers.'
        )
        return False

    with transaction.atomic():
        obj.delete()

    messages.success(request, f'{label} deleted.')

    return True

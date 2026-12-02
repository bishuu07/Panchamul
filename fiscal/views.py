from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.decorators import company_required, super_admin_required

from .backup import backup_file_path, create_fiscal_year_backup, create_full_backup
from .models import BackupRecord, FiscalYear
from .services import (
    SESSION_KEY,
    close_fiscal_year,
    get_current_fiscal_year,
    reopen_fiscal_year,
)


class FiscalYearDatesForm(forms.ModelForm):

    class Meta:
        model = FiscalYear
        fields = ['start_date', 'end_date']
        widgets = {
            'start_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'end_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
        }

    def clean(self):

        data = super().clean()
        start, end = data.get('start_date'), data.get('end_date')

        if start and end:

            if start >= end:
                raise ValidationError('Start date must be before end date.')

            overlap = FiscalYear.objects.exclude(pk=self.instance.pk).filter(
                start_date__lte=end,
                end_date__gte=start
            ).first()

            if overlap:
                raise ValidationError(f'These dates overlap FY {overlap.name}.')

        return data


def _back(request, default='fiscal:year_list'):

    target = request.POST.get('next') or request.META.get('HTTP_REFERER')

    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}
    ):
        return redirect(target)

    return redirect(default)


# ---------------------------------------------------------------------
# Year switcher (any company user)
# ---------------------------------------------------------------------

@require_POST
@company_required()
def select_year(request):

    fy = FiscalYear.objects.filter(pk=request.POST.get('fiscal_year')).first()

    if fy is None or fy.is_current:
        request.session.pop(SESSION_KEY, None)
    else:
        request.session[SESSION_KEY] = fy.pk

    return _back(request)


# ---------------------------------------------------------------------
# Fiscal years (super admin)
# ---------------------------------------------------------------------

@super_admin_required
def year_list(request):

    current = get_current_fiscal_year()

    years = FiscalYear.objects.filter(
        start_date__lte=current.end_date
    ).prefetch_related('backups')

    return render(request, 'fiscal/year_list.html', {
        'years': years,
        'current': current,
    })


@super_admin_required
def year_edit(request, pk):

    fy = get_object_or_404(FiscalYear, pk=pk)

    if fy.is_closed:
        messages.error(request, 'Reopen the fiscal year before changing its dates.')
        return redirect('fiscal:year_list')

    form = FiscalYearDatesForm(request.POST or None, instance=fy)

    if form.is_valid():
        form.save()
        messages.success(request, f'Dates of FY {fy.name} updated.')
        return redirect('fiscal:year_list')

    return render(request, 'fiscal/year_edit.html', {'form': form, 'fy': fy})


@require_POST
@super_admin_required
def year_close(request, pk):

    fy = get_object_or_404(FiscalYear, pk=pk)

    if request.POST.get('confirm') != fy.name:
        messages.error(request, f'Type {fy.name} to confirm closing the year.')
        return redirect('fiscal:year_list')

    try:
        close_fiscal_year(fy, user=request.user)
    except ValidationError as e:
        messages.error(request, ' '.join(e.messages))
    else:
        messages.success(
            request,
            f'FY {fy.name} is closed. Closing stock was recorded and backups were created.'
        )

    return redirect('fiscal:year_list')


@require_POST
@super_admin_required
def year_reopen(request, pk):

    fy = get_object_or_404(FiscalYear, pk=pk)

    try:
        reopen_fiscal_year(fy)
    except ValidationError as e:
        messages.error(request, ' '.join(e.messages))
    else:
        messages.success(request, f'FY {fy.name} is open for entries again.')

    return redirect('fiscal:year_list')


@super_admin_required
def closing_stock(request, pk):

    fy = get_object_or_404(FiscalYear, pk=pk)

    return render(request, 'fiscal/closing_stock.html', {
        'fy': fy,
        'rows': fy.closing_stock.all(),
    })


# ---------------------------------------------------------------------
# Backups (super admin)
# ---------------------------------------------------------------------

@super_admin_required
def backup_list(request):

    return render(request, 'fiscal/backup_list.html', {
        'backups': BackupRecord.objects.select_related('fiscal_year', 'created_by'),
        'years': FiscalYear.objects.filter(
            start_date__lte=get_current_fiscal_year().end_date
        ),
    })


@require_POST
@super_admin_required
def backup_create(request):

    fy_id = request.POST.get('fiscal_year')

    try:
        if fy_id:
            fy = get_object_or_404(FiscalYear, pk=fy_id)
            record = create_fiscal_year_backup(fy, user=request.user)
        else:
            record = create_full_backup(user=request.user)
    except OSError as e:
        messages.error(request, f'Backup failed: {e}')
    else:
        messages.success(request, f'Backup created: {record.file_name}')

    return _back(request, 'fiscal:backup_list')


@super_admin_required
def backup_download(request, pk):

    record = get_object_or_404(BackupRecord, pk=pk)

    try:
        path = backup_file_path(record)
    except FileNotFoundError:
        raise Http404

    if not path.exists():
        raise Http404('Backup file is missing from the backups folder.')

    return FileResponse(open(path, 'rb'), as_attachment=True, filename=record.file_name)

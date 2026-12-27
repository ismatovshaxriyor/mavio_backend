"""What AI costs, for the operator. Read only, apart from the amounts a provider says it charged.

For superusers and those given "Can see what AI costs". It shows names of workspaces and products,
never anything they hold.
"""

import csv

from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db.models import OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.http import HttpResponse, HttpResponseBadRequest
from django.template.response import TemplateResponse
from django.urls import path
from django.utils import timezone

from apps.ai.models import ProviderCredential
from apps.reports.export import safe_cell
from apps.usage import charts, report
from apps.usage.models import (
    PlatformRecord,
    ProviderStatement,
    UsageRecord,
    money,
)

PERMISSION = "usage.view_spending"
# A file is built in memory: more than this is refused rather than cut short.
MAX_EXPORT_ROWS = 100_000


class SpendingReport(UsageRecord):
    class Meta:
        proxy = True
        verbose_name = "AI spending report"
        verbose_name_plural = "AI spending report"


class _OperatorOnly(admin.ModelAdmin):
    def has_module_permission(self, request):
        return request.user.has_perm(PERMISSION)

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm(PERMISSION)


def _window(request):
    values = request.GET
    return report.period_of(
        values.get("period") or "this_month",
        month=values.get("month", ""),
        start=values.get("start", ""),
        end=values.get("end", ""),
    )


def _csv(name: str, header, rows) -> HttpResponse:
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{name}.csv"'
    response["Cache-Control"] = "no-store"
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow(header)
    for row in rows:
        writer.writerow([safe_cell(value) for value in row])
    return response


GROUPED = (
    "label",
    "calls",
    *report.TOKENS,
    "cost",
    "average_cost",
    "inexact_share",
    "fallbacks",
    "average_ms",
)
RAW = (
    "created_at",
    "adapter",
    "credential_name",
    "credential_id",
    "model_id",
    *report.TOKENS,
    "input_rate",
    "output_rate",
    "cache_read_rate",
    "cache_write_rate",
    "image_rate",
    "per_image_rate",
    "cost",
    "status",
    "duration_ms",
)
# Only a workspace's records have these.
RAW_WORKSPACE = (
    "workspace__name",
    "product_name",
    "job",
    "operation",
    "alias",
    "fallback",
    "cost_cap",
    "run_ref",
)


def _raw_rows(window):
    records = report.within(UsageRecord.objects.all(), window).order_by("created_at", "pk")
    for row in records.values_list(*RAW, *RAW_WORKSPACE).iterator():
        yield ("workspace", *row)
    platform = report.within(PlatformRecord.objects.all(), window).order_by("created_at", "pk")
    for row in platform.values_list(*RAW).iterator():
        yield ("platform", *row, *[None] * len(RAW_WORKSPACE))


@admin.register(SpendingReport)
class SpendingReportAdmin(_OperatorOnly):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_urls(self):
        def view(route, function, name):
            return path(route, self.admin_site.admin_view(function), name=f"usage_{name}")

        # None of the usual pages of a single record.
        return [
            view("", self.changelist_view, "spendingreport_changelist"),
            view("grouped.csv", self.grouped_csv, "spending_grouped"),
            view("records.csv", self.records_csv, "spending_records"),
        ]

    def _read(self, request):
        if not request.user.has_perm(PERMISSION):
            raise PermissionDenied
        group = request.GET.get("group")
        return _window(request), group if group in report.GROUPS else "credential"

    def changelist_view(self, request, extra_context=None):
        error = None
        try:
            window, group = self._read(request)
        except ValueError:
            error = "That period cannot be read; this month is shown."
            window, group = report.period_of("this_month"), "credential"
        found = report.build(window, group)
        return TemplateResponse(
            request,
            "usage/admin/spending.html",
            {
                **self.admin_site.each_context(request),
                "opts": self.model._meta,
                "title": "AI spending",
                "error": error,
                "window": window,
                "group": group,
                "group_name": report.GROUPS[group][0],
                "groups": [(key, name) for key, (name, _) in report.GROUPS.items()],
                "periods": report.PERIODS.items(),
                "period": request.GET.get("period") or "this_month",
                "chosen": request.GET,
                "query": request.GET.urlencode(),
                "report": found,
                "charts": charts.build(window, found, group),
            },
        )

    def grouped_csv(self, request):
        try:
            window, group = self._read(request)
        except ValueError:
            return HttpResponseBadRequest("That period cannot be read.")
        found = report.build(window, group)
        lines = [*found["rows"], found["platform"], found["total"]]
        name = f"ai-spending-by-{group}-{window.start:%Y%m%d}-{window.last_day:%Y%m%d}"
        return _csv(name, GROUPED, ([row[column] for column in GROUPED] for row in lines))

    def records_csv(self, request):
        try:
            window, _ = self._read(request)
        except ValueError:
            return HttpResponseBadRequest("That period cannot be read.")
        count = sum(
            report.within(model.objects.all(), window).count()
            for model in (UsageRecord, PlatformRecord)
        )
        if count > MAX_EXPORT_ROWS:
            return HttpResponseBadRequest(
                f"{count} records: at most {MAX_EXPORT_ROWS} fit one file. Choose a shorter period."
            )
        name = f"ai-records-{window.start:%Y%m%d}-{window.last_day:%Y%m%d}"
        return _csv(name, ("kind", *RAW, *RAW_WORKSPACE), _raw_rows(window))


class StatementForm(forms.ModelForm):
    credential = forms.ModelChoiceField(ProviderCredential.objects.order_by("name"))
    month = forms.DateField(help_text="Any day of the month the amount is for (UTC).")

    class Meta:
        model = ProviderStatement
        fields = ["month", "charged", "note"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Which credential and month are fixed once entered.
        if not self.instance._state.adding:
            for name in ("credential", "month"):
                self.fields.pop(name, None)

    def clean(self):
        data = super().clean()
        if self.instance._state.adding and data.get("credential") and data.get("month"):
            credential, month = data["credential"], data["month"].replace(day=1)
            data["month"] = month
            if month > timezone.now().date():
                raise forms.ValidationError("That month has not begun.")
            if ProviderStatement.objects.filter(credential_id=credential.pk, month=month).exists():
                raise forms.ValidationError("This credential and month are entered already.")
        return data


def _recorded(model):
    """The cost recorded for the outer statement's credential and month."""
    found = model.objects.filter(
        credential_id=OuterRef("credential_id"),
        created_at__gte=OuterRef("month"),
        created_at__lt=OuterRef("until"),
    )
    total = found.values("credential_id").annotate(total=Sum("cost")).values("total")
    return Coalesce(Subquery(total), Value(report.ZERO), output_field=money())


@admin.register(ProviderStatement)
class ProviderStatementAdmin(_OperatorOnly):
    form = StatementForm
    list_display = (
        "credential_name",
        "adapter",
        "month_shown",
        "charged",
        "recorded",
        "difference",
        "note",
    )

    def has_add_permission(self, request):
        return request.user.has_perm(PERMISSION)

    def has_change_permission(self, request, obj=None):
        return request.user.has_perm(PERMISSION)

    def has_delete_permission(self, request, obj=None):
        return request.user.has_perm(PERMISSION)

    def get_fields(self, request, obj=None):
        if obj:
            return ["credential_name", "adapter", "month_shown", "charged", "note"]
        return ["credential", "month", "charged", "note"]

    def get_readonly_fields(self, request, obj=None):
        return ("credential_name", "adapter", "month_shown") if obj else ()

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(of_workspaces=_recorded(UsageRecord), of_platform=_recorded(PlatformRecord))
        )

    def save_model(self, request, obj, form, change):
        if not change:
            credential = form.cleaned_data["credential"]
            obj.credential_id = credential.pk
            obj.credential_name = credential.name
            obj.adapter = credential.adapter
            obj.until = report.next_month(obj.month)
        super().save_model(request, obj, form, change)

    @admin.display(description="month", ordering="month")
    def month_shown(self, obj):
        return f"{obj.month:%Y-%m}"

    @admin.display(description="recorded here")
    def recorded(self, obj):
        return obj.of_workspaces + obj.of_platform

    @admin.display(description="charged minus recorded")
    def difference(self, obj):
        return obj.charged - obj.of_workspaces - obj.of_platform

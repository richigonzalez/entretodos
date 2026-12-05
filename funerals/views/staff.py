"""Funeral home panel. Every query is scoped to request.home (tenant isolation)."""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.db.models import Count, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from pey.client import PeyClient, PeyError, PeyUnavailable

from .. import domain, presenters, services
from ..forms import ConnectionForm, ContributorForm, HomeSettingsForm, ManualPaymentForm, PackageForm, ServiceForm
from ..management.commands.seed_demo import JURY_FAMILY_TOKEN
from ..models import Contributor, FuneralService, Package, Payment, PaymentRequest
from .common import current_jury_service, is_htmx, keep_demo_current, maybe_refresh, push_budget_spent, staff_required

STATUS_FILTERS = {
    "activos": [FuneralService.DRAFT, FuneralService.COLLECTING, FuneralService.CONFIRMED],
    "liquidados": [FuneralService.SETTLED],
    "cancelados": [FuneralService.CANCELLED],
}


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _found_message(found: int) -> str:
    if not found:
        return "Consultamos pey: no hay pagos nuevos."
    return f"Consultamos pey: {_count(found, 'pago nuevo', 'pagos nuevos')}."


def _service(request: HttpRequest, pk: int) -> FuneralService:
    return get_object_or_404(FuneralService.objects.select_related("home"), pk=pk, home=request.home, is_test=False)


def _contributor(service: FuneralService, pk: int) -> Contributor:
    return get_object_or_404(Contributor, pk=pk, service=service)


@staff_required
@require_GET
def dashboard(request: HttpRequest) -> HttpResponse:
    home = request.home
    keep_demo_current(home)
    current = request.GET.get("estado", "activos")
    base = FuneralService.objects.filter(home=home, is_test=False)
    jury = base.filter(family_token=JURY_FAMILY_TOKEN).first()  # only the live round: paid ones keep "-rN" links
    if jury is not None:
        current_jury_service(jury)
    # Subquery, not a join: summing payments next to Count(contributors) would multiply rows.
    paid = Payment.objects.filter(service=OuterRef("pk")).values("service").annotate(t=Sum("amount_cents")).values("t")
    services_qs = (
        base.filter(status__in=STATUS_FILTERS.get(current, STATUS_FILTERS["activos"]))
        .annotate(
            paid=Coalesce(Subquery(paid), 0), people=Count("contributors", distinct=True, filter=~Q(contributors__role=Contributor.GUEST))
        )
        .order_by("-created_at")
    )
    counts = {key: base.filter(status__in=statuses).count() for key, statuses in STATUS_FILTERS.items()}
    rows = []
    for service in services_qs:
        people = presenters.contributor_rows(service)
        candles = [r.candle for r in people if r.state != "excused"]
        rows.append({"service": service, "candles": candles, "label": presenters.candles_label(people)})
    active = base.filter(status__in=STATUS_FILTERS["activos"]).annotate(paid=Coalesce(Subquery(paid), 0))
    to_collect = sum(max(0, s.total_cents - s.paid) for s in active)
    pending_pushes = PaymentRequest.objects.filter(
        service__home=home, service__is_test=False, status=PaymentRequest.PENDING, channel=PaymentRequest.PUSH
    )
    authorizing = sum(1 for r in pending_pushes if r.is_live)
    month_start = timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    collected_month = base.aggregate(t=Coalesce(Sum("payments__amount_cents", filter=Q(payments__paid_at__gte=month_start)), 0))["t"]
    return render(
        request,
        "funerals/staff/dashboard.html",
        {
            "rows": rows,
            "current": current,
            "counts": counts,
            "collected_month": collected_month,
            "to_collect": to_collect,
            "authorizing": authorizing,
        },
    )


@staff_required
@require_http_methods(["GET", "POST"])
def service_new(request: HttpRequest) -> HttpResponse:
    home = request.home
    form = ServiceForm(request.POST or None, home=home)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            service = services.create_service(
                home,
                request.user,
                services.NewService(
                    deceased_name=data["deceased_name"],
                    service_type=data["service_type"],
                    lines=data["lines"],
                    deposit_pct=data["deposit_pct"],
                    deadline=data["payment_deadline_at"],
                    coordinator=(data["coordinator_name"], data["coordinator_relationship"], data["coordinator_phone"]),
                    people=data["people"],
                    wake_location=data["wake_location"],
                    wake_starts_at=data["wake_starts_at"],
                    notes_for_family=data["notes_for_family"],
                    settle_by=data["settle_by_at"],
                ),
            )
        except services.NotAllowed as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, f"Servicio {service.folio} creado. Comparte el enlace con la familia.")
            return redirect(service)
    packages = home.packages.filter(active=True)
    return render(request, "funerals/staff/service_new.html", {"form": form, "packages": packages})


def _detail_context(request: HttpRequest, service: FuneralService) -> dict:
    rows = presenters.contributor_rows(service)
    base = services.base_suggestions(service)
    people = []
    for row in rows:
        url = request.build_absolute_uri(row.contributor.get_absolute_url())
        message = presenters.share_message(row.contributor, url)
        people.append(
            {
                "row": row,
                "url": url,
                "whatsapp": presenters.whatsapp_url(message, row.contributor.phone),
                "base": base.get(row.contributor.pk, 0),
            }
        )
    family_url = request.build_absolute_uri(service.get_family_url())
    coordinator = service.coordinator()
    gifts = presenters.outside_gifts(service)
    family_text = f"Hola. Este es el enlace para organizar entre todos el pago del servicio de {service.deceased_name}: {family_url}"
    return {
        "service": service,
        "people": people,
        "candles": presenters.candles(rows, show_names=True, show_amounts=True),
        "candles_label": presenters.candles_label(rows),
        "progress": presenters.progress_for(service),
        "family_url": family_url,
        "guest_url": request.build_absolute_uri(service.get_guest_url()),
        "outside_gifts": gifts,
        "outside_count": presenters.outside_people(gifts, service),
        "unsuggested": presenters.unsuggested_cents(service, rows),
        "outside_total": sum(g.amount_cents for g in gifts),
        "family_whatsapp": presenters.whatsapp_url(family_text, coordinator.phone if coordinator else ""),
        "has_pending": any(r.state == "waiting" for r in rows),
        "payments": service.payments.select_related("contributor", "request").all()[:50],
        "activities": service.activities.all()[:25],
    }


@staff_required
@require_GET
def service_detail(request: HttpRequest, pk: int) -> HttpResponse:
    service = _service(request, pk)
    maybe_refresh(service)
    context = _detail_context(request, service)
    context.update(
        add_form=ContributorForm(),
        payment_form=ManualPaymentForm(service=service),
        line_items=service.line_items.all(),
        simulated_requests=[]
        if settings.PEY_LIVE
        else [r for r in service.requests.filter(status=PaymentRequest.PENDING).select_related("contributor") if r.is_live],
    )
    return render(request, "funerals/staff/service_detail.html", context)


@staff_required
@require_GET
def service_live(request: HttpRequest, pk: int) -> HttpResponse:
    service = _service(request, pk)
    maybe_refresh(service)
    # One poll refreshes the people table plus, out of band, the status, payments and activity.
    return render(request, "funerals/staff/partials/live_update.html", _detail_context(request, service))


def _back(service: FuneralService) -> HttpResponse:
    return redirect(reverse("service_detail", args=[service.pk]))


DEMO_SETTINGS_MESSAGE = "La cuenta de demostración es compartida con el jurado: sus ajustes no se pueden cambiar."
PAYMENTS_ONLY_MESSAGE = "Este servicio es para el jurado: se puede cobrar y pagar, pero no editar."


def _locked(request: HttpRequest, service: FuneralService) -> HttpResponse | None:
    """The jury's shared service takes payments only, so one judge cannot spoil it for the next."""
    if service.payments_only:
        messages.info(request, PAYMENTS_ONLY_MESSAGE)
        return _back(service)
    return None


@staff_required
@require_POST
def contributor_add(request: HttpRequest, pk: int) -> HttpResponse:
    service = _service(request, pk)
    if locked := _locked(request, service):
        return locked
    form = ContributorForm(request.POST)
    if form.is_valid():
        data = form.cleaned_data
        services.add_contributor(service, data["name"], data["relationship"], data["phone"])
        services.log_activity(service, request.actor, "contributor", f"Se agregó a {data['name']}.")
        messages.success(request, f"Agregamos a {data['name']}. Lo sugerido a quienes todavía no cooperan se volvió a calcular.")
    else:
        messages.error(request, "Revisa el nombre y el celular del familiar.")
    return _back(service)


@staff_required
@require_POST
def contributor_push(request: HttpRequest, pk: int, contributor_id: int) -> HttpResponse:
    service = _service(request, pk)
    contributor = _contributor(service, contributor_id)
    try:
        if request.home.connection_locked and push_budget_spent(request):
            # The demo account is shared: cap how many phones one connection can ping from it.
            raise services.NotAllowed("Se enviaron muchas solicitudes desde esta conexión. Inténtalo en una hora.")
        services.request_push(contributor, request.actor)
        messages.success(request, f"Solicitud enviada a la app bancaria de {contributor.name}.")
    except services.DemoService as exc:
        messages.info(request, str(exc))
    except (services.NotAllowed, services.PaymentServiceDown) as exc:
        messages.error(request, str(exc))
    if is_htmx(request):
        response = render(request, "funerals/staff/partials/live.html", _detail_context(request, service))
        response["HX-Trigger"] = "messages"
        return response
    return _back(service)


@staff_required
@require_POST
def contributor_excuse(request: HttpRequest, pk: int, contributor_id: int) -> HttpResponse:
    service = _service(request, pk)
    if locked := _locked(request, service):
        return locked
    contributor = _contributor(service, contributor_id)
    if contributor.is_coordinator:
        messages.error(request, "Quien coordina no puede quedar fuera: es quien cubre la diferencia.")
    else:
        services.set_excused(contributor, not contributor.excused, request.actor)
    return _back(service)


@staff_required
@require_POST
def custom_shares(request: HttpRequest, pk: int) -> HttpResponse:
    service = _service(request, pk)
    if locked := _locked(request, service):
        return locked
    if request.POST.get("mode") == "equal":
        service.split_mode = FuneralService.SPLIT_EQUAL
        service.save(update_fields=["split_mode"])
        services.recompute_shares(service)
        services.log_activity(service, request.actor, "shares", "Se volvió a sugerir lo mismo a todos.")
        return _back(service)
    amounts: dict[int, int] = {}
    for contributor in service.family():
        raw = request.POST.get(f"share_{contributor.pk}", "").strip()
        if not raw or contributor.is_coordinator:
            continue
        try:
            amounts[contributor.pk] = domain.parse_mxn(raw)
        except domain.InvalidAmount:
            messages.error(request, f"El monto de {contributor.name} no es válido.")
            return _back(service)
    if sum(amounts.values()) > service.total_cents:
        messages.error(request, "Lo sugerido suma más que el total del servicio.")
        return _back(service)
    services.set_custom_shares(service, amounts, request.actor)
    messages.success(request, "Montos actualizados. A quien coordina se le sugiere la diferencia.")
    return _back(service)


@staff_required
@require_POST
def manual_payment(request: HttpRequest, pk: int) -> HttpResponse:
    service = _service(request, pk)
    if locked := _locked(request, service):
        return locked
    form = ManualPaymentForm(request.POST, service=service)
    if form.is_valid():
        data = form.cleaned_data
        try:
            services.record_manual_payment(service, data["contributor"], data["amount"], data["method"], data["reference"], request.user)
            messages.success(request, f"Pago de {domain.format_mxn(data['amount'])} registrado.")
        except services.NotAllowed as exc:
            messages.error(request, str(exc))
    else:
        messages.error(request, "Revisa el monto del pago.")
    return _back(service)


@staff_required
@require_POST
def service_cancel(request: HttpRequest, pk: int) -> HttpResponse:
    service = _service(request, pk)
    if locked := _locked(request, service):
        return locked
    if service.status in (FuneralService.SETTLED, FuneralService.CANCELLED):
        messages.error(request, "Este servicio ya está cerrado.")
    else:
        services.cancel_service(service, request.actor)
        messages.success(request, "Servicio cancelado. Ya no se aceptan pagos.")
    return _back(service)


@staff_required
@require_POST
def service_sync(request: HttpRequest, pk: int) -> HttpResponse:
    service = _service(request, pk)
    found = 0
    try:
        for req in service.requests.filter(status=PaymentRequest.PENDING):
            found += services.sync_request(req)
    except (PeyError, PeyUnavailable, services.NotAllowed) as exc:
        messages.error(request, f"No pudimos consultar pey: {exc}")
        return _back(service)
    services.refresh_service(service)
    messages.success(request, _found_message(found))
    return _back(service)


# ---------------------------------------------------------------- settings & connection


@staff_required
@require_http_methods(["GET", "POST"])
def settings_page(request: HttpRequest) -> HttpResponse:
    home = request.home
    if request.method == "POST" and home.connection_locked:
        messages.info(request, DEMO_SETTINGS_MESSAGE)
        return redirect("settings")
    form = HomeSettingsForm(request.POST if request.POST.get("section") == "home" else None, instance=home)
    package_form = PackageForm(request.POST if request.POST.get("section") == "package" else None)
    if request.method == "POST":
        if request.POST.get("section") == "home" and form.is_valid():
            form.save()
            messages.success(request, "Datos de la funeraria guardados.")
            return redirect("settings")
        if request.POST.get("section") == "package" and package_form.is_valid():
            data = package_form.cleaned_data
            Package.objects.create(home=home, name=data["name"], description=data["description"], price_cents=data["price"])
            messages.success(request, f"Paquete «{data['name']}» agregado.")
            return redirect("settings")
    return render(
        request,
        "funerals/staff/settings.html",
        {
            "form": form,
            "package_form": package_form,
            "packages": home.packages.order_by("-active", "price_cents"),
            # Never show the shared demo account where its mail really goes.
            "team_emails": [] if home.connection_locked else services.staff_recipients(home),
            "locked": home.connection_locked,
        },
    )


@staff_required
@require_POST
def test_email(request: HttpRequest) -> HttpResponse:
    if request.home.connection_locked:
        messages.info(request, DEMO_SETTINGS_MESSAGE)
        return redirect("settings")
    try:
        sent_to = services.send_test_email(request.home)
    except services.NotAllowed as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Enviamos un correo de prueba a {', '.join(sent_to)}.")
    return redirect("settings")


@staff_required
@require_POST
def package_toggle(request: HttpRequest, package_id: int) -> HttpResponse:
    package = get_object_or_404(Package, pk=package_id, home=request.home)
    if request.home.connection_locked:
        messages.info(request, DEMO_SETTINGS_MESSAGE)
        return redirect("settings")
    package.active = not package.active
    package.save(update_fields=["active"])
    return redirect("settings")


def _validate_key(api_key: str) -> str:
    """Returns an error message, or "" when pey accepts the key."""
    try:
        PeyClient(api_key, base_url=settings.PEY_BASE_URL).list_transactions()
    except PeyError as exc:
        if exc.auth_error:
            return "pey rechazó la llave. Revisa que sea una API key activa de producción."
        return f"pey respondió con un error: {exc}"
    except PeyUnavailable:
        return "No pudimos comunicarnos con pey. Inténtalo de nuevo."
    return ""


@staff_required
@require_http_methods(["GET", "POST"])
def connection(request: HttpRequest) -> HttpResponse:
    home = request.home
    if request.method == "POST" and not settings.PEY_LIVE:
        # Real pey keys never get stored outside production.
        messages.error(request, "En este ambiente los cobros son simulados y no se guardan llaves de pey.")
        return redirect("connection")
    if request.method == "POST" and home.connection_locked:
        messages.info(request, "La cuenta de demostración tiene la conexión con pey fija para que el jurado siempre pueda pagar.")
        return redirect("connection")
    form = ConnectionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        api_key = form.cleaned_data["api_key"].strip()
        secret = form.cleaned_data["webhook_secret"]
        if api_key:
            error = _validate_key(api_key)
            if error:
                form.add_error("api_key", error)
            else:
                home.pey_api_key = api_key
                home.pey_key_validated_at = None
        if secret and not form.errors:
            home.pey_webhook_secret = secret
        if not form.errors and (api_key or secret):
            home.save()
            messages.success(request, "Conexión guardada.")
            return redirect("connection")
    test = PaymentRequest.objects.filter(service__home=home, service__is_test=True).order_by("-created_at").first()
    webhook_url = request.build_absolute_uri(reverse("pey_webhook", args=[home.webhook_token]))
    return render(request, "funerals/staff/connection.html", {"form": form, "webhook_url": webhook_url, "test": test})


@staff_required
@require_POST
def connection_test(request: HttpRequest) -> HttpResponse:
    try:
        req = services.start_connection_test(request.home)
    except (services.NotAllowed, services.PaymentServiceDown) as exc:
        messages.error(request, str(exc))
        return redirect("connection")
    return render(request, "funerals/staff/partials/connection_test.html", _test_context(req))


def _test_context(req: PaymentRequest | None) -> dict:
    if req is None:
        return {"test": None}
    return {"test": req, "svg": presenters.qr_svg(req.qr_string, "QR de prueba por 1 centavo") if req.qr_string else ""}


@staff_required
@require_GET
def connection_test_status(request: HttpRequest) -> HttpResponse:
    req = PaymentRequest.objects.filter(service__home=request.home, service__is_test=True).order_by("-created_at").first()
    if req and req.status == PaymentRequest.PENDING:
        services.refresh_service(req.service)
        req.refresh_from_db()
    return render(request, "funerals/staff/partials/connection_test.html", _test_context(req))


@staff_required
@require_POST
def reconcile(request: HttpRequest) -> HttpResponse:
    try:
        stats = services.reconcile(request.home, since=timezone.now() - timedelta(days=7))
    except (PeyError, PeyUnavailable, services.NotAllowed) as exc:
        messages.error(request, f"No pudimos conciliar: {exc}")
    else:
        messages.success(
            request,
            f"Revisamos {_count(stats['seen'], 'pago', 'pagos')} de los últimos 7 días y recuperamos {stats['imported']}."
            + (f" {_count(stats['unmatched'], 'no corresponde', 'no corresponden')} a ningún servicio." if stats["unmatched"] else ""),
        )
    return redirect("connection")


@staff_required
@require_POST
def simulate_payment(request: HttpRequest, request_id: int) -> HttpResponse:
    """Staging only: marks a simulated request as paid, through the same code as a pey webhook."""
    if settings.PEY_LIVE:
        raise Http404
    req = get_object_or_404(PaymentRequest.objects.select_related("service", "contributor"), pk=request_id, service__home=request.home)
    amount = None
    if request.POST.get("amount"):
        try:
            amount = domain.parse_mxn(request.POST["amount"])
        except domain.InvalidAmount:
            messages.error(request, "Escribe un monto en pesos, por ejemplo 500.")
            return redirect(req.service.get_absolute_url())
    try:
        payment = services.simulate_payment(req, amount)
    except services.NotAllowed as exc:
        messages.error(request, str(exc))
    else:
        who = req.contributor.name if req.contributor else ("alguien en la sala" if req.created_by == services.SALA else "la familia")
        messages.success(request, f"Pago simulado de {domain.format_mxn(payment.amount_cents)} de {who}.")
    if req.service.is_test:
        return redirect("connection")
    return redirect(req.service.get_absolute_url())

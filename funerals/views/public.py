"""Pages without login: landing, signup, the family coordinator page and each contributor's page.

Family and contributor pages are reached through unguessable tokens shared by WhatsApp.
"""

from __future__ import annotations

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.core.cache import cache
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .. import domain, presenters, services
from ..forms import ContributorForm, FamilyAccessForm, GuestForm, PushForm, SignupForm
from ..management.commands.seed_demo import DEMO_CONTRIBUTOR_TOKEN
from ..models import Contributor, FuneralHome, FuneralService, Membership, Payment, PaymentRequest
from .common import (
    client_ip,
    current_jury_service,
    guest_budget_spent,
    maybe_refresh,
    phone_pushes_exhausted,
    push_budget_spent,
    record_phone_push,
)

FAMILY_MAX_ATTEMPTS = 5
FAMILY_LOCK_SECONDS = 15 * 60


# Fictional family for the animated example on the landing page (amounts in cents).
LANDING_STAGE = [
    ("Laura", 560_000),
    ("Jorge", 560_000),
    ("Marta", 560_000),
    ("Andrés", 420_000),
    ("Sofía", 350_000),
    ("Tomás", 350_000),
]


@require_GET
def landing(request: HttpRequest) -> HttpResponse:
    demo = Contributor.objects.filter(token=DEMO_CONTRIBUTOR_TOKEN).select_related("service").first()
    total = sum(amount for _, amount in LANDING_STAGE)
    deposit = total * 30 // 100
    return render(
        request,
        "funerals/landing.html",
        {"demo": demo, "stage": LANDING_STAGE, "stage_total": total, "stage_deposit": deposit, "stage_deposit_pct": 30},
    )


@require_http_methods(["GET", "POST"])
def signup(request: HttpRequest) -> HttpResponse:
    if request.user.is_authenticated and hasattr(request.user, "membership"):
        return redirect("dashboard")
    form = SignupForm(request.POST or None)
    throttle_key = f"signups:{client_ip(request)}"
    if request.method == "POST" and cache.get(throttle_key, 0) >= settings.SIGNUPS_PER_HOUR_PER_IP:
        form.is_valid()
        form.add_error(None, "Se registraron demasiadas funerarias desde esta conexión. Inténtalo en una hora.")
        return render(request, "registration/signup.html", {"form": form}, status=429)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        first, _, last = data["full_name"].strip().partition(" ")
        with transaction.atomic():
            user = get_user_model().objects.create_user(
                username=data["email"], email=data["email"], password=data["password"], first_name=first[:150], last_name=last[:150]
            )
            home = FuneralHome.objects.create(name=data["home_name"].strip(), email=data["email"])
            Membership.objects.create(user=user, home=home, role=Membership.OWNER)
        if not cache.add(throttle_key, 1, 60 * 60):
            cache.incr(throttle_key)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        return redirect("connection")
    return render(request, "registration/signup.html", {"form": form})


# ---------------------------------------------------------------- contributor page


def _contributor(token: str) -> Contributor:
    lookup = Contributor.objects.select_related("service", "service__home").filter(token=token, service__is_test=False)
    contributor = lookup.first()
    if contributor is None:
        raise Http404
    if current_jury_service(contributor.service) is not contributor.service:
        contributor = lookup.get()  # the link now belongs to the jury's new round
    return contributor


def _contributor_state(contributor: Contributor) -> dict:
    service = contributor.service
    contributor.refresh_from_db()
    pending = contributor.pending_cents
    given = contributor.paid_cents
    live_push = next(
        (r for r in contributor.requests.filter(channel=PaymentRequest.PUSH, status=PaymentRequest.PENDING) if r.is_live), None
    )
    if given > 0 and not live_push:
        state = "paid"
    elif not service.is_open or service.pending_cents <= 0:
        state = "closed"
    elif live_push:
        state = "waiting"
    elif contributor.excused:
        state = "excused"
    else:
        state = "open"
    payments = list(contributor.payments.order_by("-paid_at"))
    simulated = None
    if not settings.PEY_LIVE and state != "closed":
        simulated = next((r for r in contributor.requests.filter(status=PaymentRequest.PENDING) if r.is_live), None)
    return {
        "contributor": contributor,
        "service": service,
        "home": service.home,
        "state": state,
        "pending_cents": pending,
        "given_cents": given,
        "room_cents": service.pending_cents if service.is_open else 0,
        "live_push": live_push,
        "payments": payments,
        "progress": presenters.progress_for(service),
        "simulated_request": simulated,
    }


@require_GET
def contributor_page(request: HttpRequest, token: str) -> HttpResponse:
    contributor = _contributor(token)
    service = contributor.service
    maybe_refresh(service)
    context = _contributor_state(contributor)
    rows = presenters.contributor_rows(service)
    context["candles"] = presenters.candles(
        rows, me=contributor, show_names=service.show_names_to_family, show_amounts=service.show_amounts_to_family
    )
    context["candles_label"] = presenters.candles_label(rows)
    context["push_form"] = PushForm(initial={"amount": context["pending_cents"] or None})
    context["card_return"] = request.GET.get("pago") == "tarjeta"
    context["version"] = _state_version(context)
    if request.GET.get("pagar") == "qr" and context["state"] == "waiting" and not context["given_cents"]:
        # The request to their phone did not arrive (or someone else sent it): let them pay with a QR.
        # The version stays "waiting" so polling does not reload the page while the request is live.
        context["state"] = "open"
    context["qr_first"] = request.GET.get("pagar") == "qr" and context["state"] in ("open", "excused")
    return render(request, "funerals/contributor.html", context)


def _state_version(context: dict) -> str:
    # Only what changes this person's own page: a payment from someone else must not reload it
    # while they are typing an amount.
    return f"{context['state']}-{context['given_cents']}"


@require_GET
def contributor_status(request: HttpRequest, token: str) -> HttpResponse:
    """Polled by the page. 204 while nothing changed; otherwise asks htmx to reload the page."""
    contributor = _contributor(token)
    maybe_refresh(contributor.service)
    if _state_version(_contributor_state(contributor)) == request.GET.get("v", ""):
        return HttpResponse(status=204)
    response = HttpResponse(status=200)
    response["HX-Refresh"] = "true"
    return response


@require_POST
def contributor_push(request: HttpRequest, token: str) -> HttpResponse:
    contributor = _contributor(token)
    guest = contributor.is_guest
    form = PushForm(request.POST)
    phone = (form.cleaned_data.get("phone") or contributor.phone) if form.is_valid() else ""
    if form.is_valid() and push_budget_spent(request, service=contributor.service if guest else None):
        # Anyone holding a link can type any number: cap how many phones one connection can ping.
        messages.error(request, "Se enviaron muchas solicitudes desde esta conexión. Paga con el código QR o inténtalo en una hora.")
    elif form.is_valid() and guest and phone and phone_pushes_exhausted(contributor.service, phone):
        messages.error(request, "A ese celular ya le enviamos varias solicitudes hoy. Paga con el código QR.")
    elif form.is_valid():
        try:
            services.request_push(
                contributor,
                "invitado" if guest else "aportante",
                phone=form.cleaned_data["phone"] or None,
                amount_cents=form.cleaned_data["amount"],
            )
            if guest and phone:
                record_phone_push(contributor.service, phone)
        except services.DemoService as exc:
            messages.info(request, str(exc))
        except (services.NotAllowed, services.PaymentServiceDown) as exc:
            messages.error(request, str(exc))
    else:
        messages.error(request, next(iter(form.errors.values()))[0])
    return redirect(contributor.get_absolute_url())


@require_POST
def contributor_qr(request: HttpRequest, token: str) -> HttpResponse:
    contributor = _contributor(token)
    context: dict = {"contributor": contributor}
    form = PushForm(request.POST)
    if not form.is_valid() and "amount" in form.errors:
        context["error"] = form.errors["amount"][0]
        return render(request, "funerals/partials/qr.html", context)
    try:
        req = services.request_qr(contributor.service, "aportante", contributor=contributor, amount_cents=form.cleaned_data.get("amount"))
        context.update(req=req, svg=presenters.qr_svg(req.qr_string, f"QR CoDi por {req.amount_cents / 100:.2f} pesos"))
    except services.DemoService as exc:
        context["notice"] = str(exc)
    except (services.NotAllowed, services.PaymentServiceDown) as exc:
        context["error"] = str(exc)
    return render(request, "funerals/partials/qr.html", context)


@require_GET
def contributor_card(request: HttpRequest, token: str) -> HttpResponse:
    """Creates (or reuses) a pey payment link for the chosen amount and sends the payer there.

    A GET link on purpose: the CSP's form-action 'self' would stop a form that redirects to pey.
    """
    contributor = _contributor(token)
    page = request.build_absolute_uri(contributor.get_absolute_url())
    form = PushForm({"amount": request.GET.get("monto", "")})
    if not form.is_valid() and "amount" in form.errors:
        messages.error(request, form.errors["amount"][0])
        return redirect(contributor.get_absolute_url())
    try:
        req = services.request_link(
            contributor, "aportante", success_url=f"{page}?pago=tarjeta", back_url=page, amount_cents=form.cleaned_data.get("amount")
        )
    except services.DemoService as exc:
        messages.info(request, str(exc))
        return redirect(contributor.get_absolute_url())
    except (services.NotAllowed, services.PaymentServiceDown) as exc:
        messages.error(request, str(exc))
        return redirect(contributor.get_absolute_url())
    return redirect(req.payment_link_url)


@require_POST
def contributor_simulate(request: HttpRequest, token: str) -> HttpResponse:
    """Staging only: marks this person's open request as paid, as if their bank had paid it."""
    if settings.PEY_LIVE:
        raise Http404
    contributor = _contributor(token)
    req = next((r for r in contributor.requests.filter(status=PaymentRequest.PENDING) if r.is_live), None)
    if req is None:
        messages.error(request, "No hay un cobro pendiente que simular.")
    else:
        try:
            services.simulate_payment(req)
        except services.NotAllowed as exc:
            messages.error(request, str(exc))
    return redirect(contributor.get_absolute_url())


@require_GET
def receipt(request: HttpRequest, token: str, payment_id: int) -> HttpResponse:
    contributor = _contributor(token)
    payment = get_object_or_404(Payment, pk=payment_id, contributor=contributor)
    response = HttpResponse(presenters.receipt_pdf(payment), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="comprobante-{payment.receipt_number}.pdf"'
    return response


# ---------------------------------------------------------------- family coordinator page


def _family_session_key(service: FuneralService) -> str:
    return f"family:{service.pk}"


def _family_service(token: str) -> FuneralService:
    service = get_object_or_404(FuneralService.objects.select_related("home"), family_token=token, is_test=False)
    return current_jury_service(service)


def _needs_family_check(request: HttpRequest, service: FuneralService, coordinator: Contributor | None) -> bool:
    """The coordinator's page asks for the last 4 digits of their phone, except on the jury's shared service."""
    if service.payments_only or request.session.get(_family_session_key(service)):
        return False
    return bool(coordinator and coordinator.phone_last4)


def _family_version(service: FuneralService) -> str:
    rows = presenters.contributor_rows(service)
    return f"{service.status}-{service.paid_cents}-" + ".".join(f"{r.contributor.pk}{r.state[0]}" for r in rows)


@require_http_methods(["GET", "POST"])
def family_page(request: HttpRequest, token: str) -> HttpResponse:
    service = _family_service(token)
    coordinator = service.coordinator()
    if _needs_family_check(request, service, coordinator):
        lock_key = f"family-attempts:{service.pk}"
        attempts = cache.get(lock_key, 0)
        form = FamilyAccessForm(request.POST or None)
        error = ""
        if attempts >= FAMILY_MAX_ATTEMPTS:
            error = "Demasiados intentos. Espera 15 minutos o pide el enlace a la funeraria."
        elif request.method == "POST" and form.is_valid():
            if form.cleaned_data["last4"] == coordinator.phone_last4:
                request.session[_family_session_key(service)] = True
                cache.delete(lock_key)
                return redirect(service.get_family_url())
            cache.set(lock_key, attempts + 1, FAMILY_LOCK_SECONDS)
            error = "Esos dígitos no coinciden con el celular registrado."
        return render(request, "funerals/family_access.html", {"service": service, "form": form, "error": error}, status=200)

    can_add = service.home.coordinator_can_edit and not service.payments_only
    add_form = ContributorForm(request.POST or None) if can_add else None
    if request.method == "POST":
        if add_form is None or not service.is_open:
            return redirect(service.get_family_url())
        if add_form.is_valid():
            data = add_form.cleaned_data
            services.add_contributor(service, data["name"], data["relationship"], data["phone"])
            services.log_activity(service, coordinator.name if coordinator else "Familia", "contributor", f"Se agregó a {data['name']}.")
            return redirect(service.get_family_url())

    maybe_refresh(service)
    people = []
    rows = presenters.contributor_rows(service)
    for row in rows:
        url = request.build_absolute_uri(row.contributor.get_absolute_url())
        people.append({"row": row, "url": url, "whatsapp": presenters.whatsapp_url(presenters.share_message(row.contributor, url))})
    guest_url = request.build_absolute_uri(service.get_guest_url())
    gifts = presenters.outside_gifts(service)
    return render(
        request,
        "funerals/family.html",
        {
            "guest_url": guest_url,
            "guest_whatsapp": presenters.whatsapp_url(presenters.guest_message(service, guest_url)),
            "gifts": gifts,
            "outside_count": presenters.outside_people(gifts, service),
            "unsuggested": presenters.unsuggested_cents(service, rows),
            "service": service,
            "home": service.home,
            "coordinator": coordinator,
            "people": people,
            "candles": presenters.candles(rows, me=coordinator, show_names=True, show_amounts=True),
            "candles_label": presenters.candles_label(rows),
            "progress": presenters.progress_for(service),
            "add_form": add_form,
            "activities": service.activities.all()[:12],
            "version": _family_version(service),
        },
    )


@require_GET
def family_status(request: HttpRequest, token: str) -> HttpResponse:
    """Polled by the family page. 204 while nothing changed; otherwise asks htmx to reload the page."""
    service = _family_service(token)
    if _needs_family_check(request, service, service.coordinator()):
        return HttpResponse(status=403)
    maybe_refresh(service)
    if _family_version(service) == request.GET.get("v", ""):
        return HttpResponse(status=204)
    response = HttpResponse(status=200)
    response["HX-Refresh"] = "true"
    return response


# ---------------------------------------------------------------- people outside the family


def _guest_service(token: str) -> FuneralService:
    service = get_object_or_404(FuneralService.objects.select_related("home"), guest_token=token, is_test=False)
    return current_jury_service(service)


@require_http_methods(["GET", "POST"])
def guest_page(request: HttpRequest, token: str) -> HttpResponse:
    """Anyone with the link can cooperate with any amount, no account and no suggestion."""
    service = _guest_service(token)
    form = GuestForm(request.POST or None)
    open_ = service.is_open and service.pending_cents > 0
    if request.method == "POST" and open_ and form.is_valid():
        data = form.cleaned_data
        wants_push = request.POST.get("via") != "otro"
        if data["amount"] > service.pending_cents:
            # Someone outside the family never learns the family's balance, not even from an error.
            form.add_error("amount", "Esa cantidad es más de lo que falta para cubrir el servicio. Prueba con una cantidad menor.")
        elif wants_push and not data["phone"]:
            form.add_error("phone", "Escribe tu celular para recibir la solicitud de CoDi, o elige pagar con QR.")
        elif wants_push and phone_pushes_exhausted(service, data["phone"]):
            form.add_error("phone", "A ese celular ya le enviamos varias solicitudes hoy. Elige pagar con QR.")
        elif guest_budget_spent(request, service):
            form.add_error(None, "Se registraron muchas cooperaciones desde esta conexión. Inténtalo en una hora.")
        else:
            try:
                guest = services.add_guest(service, data["name"], data["amount"], data["message"])
            except services.NotAllowed as exc:
                form.add_error(None, str(exc))
            else:
                qr_first = f"{guest.get_absolute_url()}?pagar=qr"
                if not wants_push:
                    return redirect(qr_first)
                if push_budget_spent(request, service=service):
                    messages.info(
                        request, "Desde esta red ya se enviaron muchas solicitudes. Paga con el código QR desde la app de tu banco."
                    )
                    return redirect(qr_first)
                try:
                    services.request_push(guest, "invitado", phone=data["phone"], amount_cents=data["amount"])
                except services.DemoService as exc:
                    messages.info(request, str(exc))
                except (services.NotAllowed, services.PaymentServiceDown) as exc:
                    messages.error(request, str(exc))
                    return redirect(qr_first)
                else:
                    record_phone_push(service, data["phone"])
                return redirect(guest.get_absolute_url())
    return render(
        request,
        "funerals/guest.html",
        {"service": service, "home": service.home, "form": form, "open": open_, "people": presenters.people_who_cooperated(service)},
    )


def _sala_context(request: HttpRequest, service: FuneralService) -> dict:
    context: dict = {"service": service, "home": service.home, "people": presenters.people_who_cooperated(service)}
    if service.status == FuneralService.CANCELLED:
        context["cancelled"] = True
        return context
    if not service.is_open or service.pending_cents <= 0:
        context["covered"] = True
        return context
    if not service.is_demo and services.sala_mode(service) == "link":
        services.close_sala_qr(service)
        url = request.build_absolute_uri(service.get_guest_url())
        context.update(mode="link", svg=presenters.qr_svg(url, "Código QR para cooperar desde tu celular"))
        return context
    context["mode"] = "open"
    try:
        req = services.request_sala_qr(service)
    except services.DemoService as exc:
        context["notice"] = str(exc)
    except (services.NotAllowed, services.PaymentServiceDown) as exc:
        context["error"] = str(exc)
    else:
        context.update(req=req, svg=presenters.qr_svg(req.qr_string, "Código QR de CoDi para cooperar"))
        if not settings.PEY_LIVE:
            context["simulated_request"] = req
    return context


@require_GET
def sala_page(request: HttpRequest, token: str) -> HttpResponse:
    """The wake-room screen: a CoDi QR where each person types how much, and nothing about amounts."""
    service = _guest_service(token)
    maybe_refresh(service)
    return render(request, "funerals/sala.html", _sala_context(request, service))


@require_GET
def sala_status(request: HttpRequest, token: str) -> HttpResponse:
    """Polled by the screen: re-renders the panel so a new QR, the count or "ya está cubierto" show up."""
    service = _guest_service(token)
    maybe_refresh(service)
    return render(request, "funerals/partials/sala_panel.html", _sala_context(request, service))


@require_POST
def sala_simulate(request: HttpRequest, token: str) -> HttpResponse:
    """Staging only: someone scans the screen and pays the amount typed here."""
    if settings.PEY_LIVE:
        raise Http404
    service = _guest_service(token)
    req = get_object_or_404(PaymentRequest, pk=request.POST.get("request", ""), service=service, created_by=services.SALA)
    try:
        services.simulate_payment(req, domain.parse_mxn(request.POST.get("amount", "")))
    except domain.InvalidAmount:
        messages.error(request, "Escribe un monto en pesos, por ejemplo 500.")
    except services.NotAllowed as exc:
        messages.error(request, str(exc))
    return redirect(service.get_sala_url())

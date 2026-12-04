"""Forms. Money is typed as pesos and stored as integer cents."""

from __future__ import annotations

import base64
import binascii
from typing import Any

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.utils import timezone

from . import domain
from .models import Contributor, FuneralHome, FuneralService, Package


class MoneyField(forms.CharField):
    """Accepts "$24,000.50" style input and cleans to integer cents."""

    def __init__(self, *args: Any, min_cents: int = 1, **kwargs: Any) -> None:
        self.min_cents = min_cents
        kwargs.setdefault("widget", forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off", "placeholder": "0.00"}))
        super().__init__(*args, **kwargs)

    def to_python(self, value: Any) -> int | None:  # type: ignore[override]
        value = super().to_python(value)
        if value in self.empty_values:
            return None
        try:
            cents = domain.parse_mxn(value)
        except domain.InvalidAmount as exc:
            raise forms.ValidationError("Escribe un monto en pesos, por ejemplo 24,000 o 1500.50.") from exc
        if cents < self.min_cents:
            raise forms.ValidationError("El monto debe ser mayor a cero.")
        if cents > 100_000_000:
            raise forms.ValidationError("El monto es demasiado alto.")
        return cents

    def prepare_value(self, value: Any) -> Any:
        if isinstance(value, int):
            pesos, cents = divmod(value, 100)
            return f"{pesos:,}" if not cents else f"{pesos:,}.{cents:02d}"
        return value


class PhoneField(forms.CharField):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("max_length", 20)
        kwargs.setdefault(
            "widget", forms.TextInput(attrs={"inputmode": "tel", "autocomplete": "tel-national", "placeholder": "10 dígitos"})
        )
        super().__init__(*args, **kwargs)

    def clean(self, value: Any) -> str:
        value = super().clean(value)
        if not value:
            return ""
        normalized = domain.normalize_phone(value)
        if not normalized:
            raise forms.ValidationError("Escribe un celular de 10 dígitos.")
        return normalized


class DateTimeLocalInput(forms.DateTimeInput):
    input_type = "datetime-local"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(format="%Y-%m-%dT%H:%M", **kwargs)


class SignupForm(forms.Form):
    home_name = forms.CharField(label="Nombre de la funeraria", max_length=120)
    full_name = forms.CharField(label="Tu nombre", max_length=120)
    email = forms.EmailField(label="Correo")
    password = forms.CharField(label="Contraseña", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}), min_length=10)

    def clean_email(self) -> str:
        email = self.cleaned_data["email"].strip().lower()
        if get_user_model().objects.filter(username__iexact=email).exists():
            raise forms.ValidationError("Ya existe una cuenta con ese correo.")
        return email

    def clean_password(self) -> str:
        password = self.cleaned_data["password"]
        validate_password(password)
        return password


class ServiceForm(forms.Form):
    deceased_name = forms.CharField(label="Nombre de la persona fallecida", max_length=150)
    service_type = forms.ChoiceField(label="Tipo de servicio", choices=FuneralService.TYPES)
    package = forms.ModelChoiceField(label="Paquete", queryset=Package.objects.none(), required=False, empty_label="Sin paquete")
    extra_lines = forms.CharField(
        label="Conceptos adicionales",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Arreglo floral, 3500\nEsquela en periódico, 1200"}),
        help_text="Uno por línea: concepto, monto.",
    )
    deposit_pct = forms.IntegerField(label="Anticipo para confirmar (%)", min_value=0, max_value=100)
    payment_deadline_at = forms.DateTimeField(label="Fecha límite del anticipo", required=False, widget=DateTimeLocalInput())
    settle_by_at = forms.DateTimeField(
        label="Liquidar antes de",
        required=False,
        widget=DateTimeLocalInput(),
        help_text="Por ejemplo, la salida del cortejo. La familia lo ve como la hora para terminar de pagar.",
    )
    wake_location = forms.CharField(label="Lugar de la velación", max_length=200, required=False)
    wake_starts_at = forms.DateTimeField(label="Inicio de la velación", required=False, widget=DateTimeLocalInput())
    notes_for_family = forms.CharField(
        label="Mensaje para la familia", required=False, max_length=600, widget=forms.Textarea(attrs={"rows": 2})
    )
    coordinator_name = forms.CharField(label="Nombre", max_length=120)
    coordinator_relationship = forms.CharField(label="Parentesco", max_length=60, required=False)
    coordinator_phone = PhoneField(label="Celular", required=False)
    people = forms.CharField(
        label="Familiares que van a cooperar",
        required=False,
        widget=forms.Textarea(attrs={"rows": 5, "placeholder": "Laura Pérez, hermana, 55 1234 5678\nJorge Pérez, hijo"}),
        help_text="Uno por línea: nombre, parentesco, celular. Parentesco y celular son opcionales.",
    )

    def __init__(self, *args: Any, home: FuneralHome, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.home = home
        self.fields["package"].queryset = home.packages.filter(active=True)
        self.fields["package"].label_from_instance = lambda p: f"{p.name} ({domain.format_mxn(p.price_cents)})"
        self.fields["deposit_pct"].initial = home.default_deposit_pct

    def clean_settle_by_at(self) -> Any:
        value = self.cleaned_data.get("settle_by_at")
        if value and value <= timezone.now():
            raise forms.ValidationError("Elige una fecha y hora que todavía no pasen.")
        return value

    def clean_extra_lines(self) -> list[tuple[str, int]]:
        try:
            return domain.parse_line_items(self.cleaned_data.get("extra_lines", ""))
        except domain.InvalidLine as exc:
            raise forms.ValidationError(str(exc)) from exc

    def clean_people(self) -> list[tuple[str, str, str]]:
        people = domain.parse_people(self.cleaned_data.get("people", ""))
        if len(people) > 30:
            raise forms.ValidationError("Agrega máximo 30 familiares por servicio.")
        return people

    def clean(self) -> dict[str, Any]:
        data = super().clean()
        package = data.get("package")
        lines = list(data.get("extra_lines") or [])
        if package:
            lines.insert(0, (package.name, package.price_cents))
        if not lines and not self.errors:
            raise forms.ValidationError("Elige un paquete o agrega al menos un concepto con monto.")
        data["lines"] = lines
        return data


class ContributorForm(forms.Form):
    name = forms.CharField(label="Nombre", max_length=120)
    relationship = forms.CharField(label="Parentesco", max_length=60, required=False)
    phone = PhoneField(label="Celular", required=False)


class PushForm(forms.Form):
    """One form for every way to pay: the amount someone chooses, and their phone for CoDi."""

    amount = MoneyField(label="¿Con cuánto quieres cooperar?", required=False)
    phone = PhoneField(label="Tu celular", required=False)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["amount"].widget.attrs.update({"placeholder": "", "aria-describedby": "amount-hint"})


class GuestForm(forms.Form):
    """Someone outside the family: they choose the amount; name and words are optional."""

    amount = MoneyField(label="¿Con cuánto quieres cooperar?")
    name = forms.CharField(label="Tu nombre", max_length=120, required=False)
    message = forms.CharField(
        label="Unas palabras para la familia",
        max_length=280,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "maxlength": 280}),
    )
    phone = PhoneField(label="Tu celular", required=False)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["amount"].widget.attrs.update({"placeholder": "", "aria-describedby": "amount-hint"})
        self.fields["name"].widget.attrs.update({"autocomplete": "name"})


class FamilyAccessForm(forms.Form):
    last4 = forms.CharField(
        label="Últimos 4 dígitos de tu celular",
        min_length=4,
        max_length=4,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off", "pattern": "[0-9]{4}"}),
    )


class ManualPaymentForm(forms.Form):
    contributor = forms.ModelChoiceField(
        label="¿Quién pagó?", queryset=Contributor.objects.none(), required=False, empty_label="Sin asignar"
    )
    amount = MoneyField(label="Monto")
    method = forms.ChoiceField(
        label="Forma de pago", choices=[("cash", "Efectivo"), ("transfer", "Transferencia"), ("card", "Tarjeta en mostrador")]
    )
    reference = forms.CharField(label="Referencia", max_length=120, required=False)

    def __init__(self, *args: Any, service: FuneralService, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["contributor"].queryset = service.family()


class HomeSettingsForm(forms.ModelForm):
    class Meta:
        model = FuneralHome
        fields = [
            "name",
            "phone",
            "email",
            "address",
            "default_deposit_pct",
            "push_expiration_minutes",
            "qr_expiration_hours",
            "allow_card",
            "coordinator_can_edit",
        ]
        labels = {
            "name": "Nombre de la funeraria",
            "push_expiration_minutes": "Minutos para autorizar un cobro",
            "qr_expiration_hours": "Horas que dura un código QR",
            "allow_card": "Aceptar pagos con tarjeta",
            "coordinator_can_edit": "Quien coordina puede agregar familiares",
        }
        help_texts = {
            "phone": "Aparece en las páginas de la familia para dudas.",
            "default_deposit_pct": "Lo que debe estar pagado para confirmar un servicio.",
            "push_expiration_minutes": "Tiempo que tiene el familiar para autorizar en su banco.",
            "allow_card": "Necesitas una cuenta de Stripe conectada a tu llave en el portal de pey.",
        }

    def clean_default_deposit_pct(self) -> int:
        value = self.cleaned_data["default_deposit_pct"]
        if value > 100:
            raise forms.ValidationError("Usa un porcentaje entre 0 y 100.")
        return value

    def clean_push_expiration_minutes(self) -> int:
        value = self.cleaned_data["push_expiration_minutes"]
        if not 6 <= value <= 1440:
            raise forms.ValidationError("CoDi pide al menos 6 minutos; máximo 24 horas.")
        return value

    def clean_qr_expiration_hours(self) -> int:
        value = self.cleaned_data["qr_expiration_hours"]
        if not 1 <= value <= 720:
            raise forms.ValidationError("Usa entre 1 y 720 horas.")
        return value


class PackageForm(forms.Form):
    name = forms.CharField(label="Nombre", max_length=120)
    description = forms.CharField(label="Incluye", max_length=255, required=False)
    price = MoneyField(label="Precio")


class ConnectionForm(forms.Form):
    api_key = forms.CharField(
        label="API key de pey",
        required=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "off", "placeholder": "Pega tu llave"}, render_value=False),
    )
    webhook_secret = forms.CharField(
        label="Secreto del webhook",
        required=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "off", "placeholder": "Pega el secreto que muestra pey"}, render_value=False),
    )

    def clean_webhook_secret(self) -> str:
        """pey signs with Standard Webhooks; the secret is base64, usually prefixed with "whsec_"."""
        secret = self.cleaned_data.get("webhook_secret", "").strip()
        if not secret:
            return ""
        try:
            key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
        except (binascii.Error, ValueError):
            key = b""
        if len(key) < 16:
            raise forms.ValidationError("Ese no parece el secreto del webhook. Cópialo completo desde el portal de pey.")
        return secret

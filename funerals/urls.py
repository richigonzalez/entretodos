from django.contrib.auth import views as auth_views
from django.urls import path

from .views import auth, integrations, public, staff

urlpatterns = [
    path("", public.landing, name="home"),
    path("registro/", public.signup, name="signup"),
    path("entrar/", auth.ThrottledLoginView.as_view(), name="login"),
    path("salir/", auth_views.LogoutView.as_view(), name="logout"),
    # Family and contributors (token links)
    path("f/<str:token>/", public.family_page, name="family_page"),
    path("f/<str:token>/estado/", public.family_status, name="family_status"),
    path("a/<str:token>/", public.contributor_page, name="contributor_page"),
    path("a/<str:token>/estado/", public.contributor_status, name="contributor_status"),
    path("a/<str:token>/celular/", public.contributor_push, name="contributor_push"),
    path("a/<str:token>/qr/", public.contributor_qr, name="contributor_qr"),
    path("a/<str:token>/tarjeta/", public.contributor_card, name="contributor_card"),
    path("a/<str:token>/comprobante/<int:payment_id>/", public.receipt, name="receipt"),
    path("a/<str:token>/simular-pago/", public.contributor_simulate, name="contributor_simulate"),
    path("cooperar/<str:token>/", public.guest_page, name="guest_page"),
    path("sala/<str:token>/", public.sala_page, name="sala_page"),
    path("sala/<str:token>/estado/", public.sala_status, name="sala_status"),
    path("sala/<str:token>/simular-pago/", public.sala_simulate, name="sala_simulate"),
    # Funeral home panel
    path("panel/", staff.dashboard, name="dashboard"),
    path("panel/servicios/nuevo/", staff.service_new, name="service_new"),
    path("panel/servicios/<int:pk>/", staff.service_detail, name="service_detail"),
    path("panel/servicios/<int:pk>/en-vivo/", staff.service_live, name="service_live"),
    path("panel/servicios/<int:pk>/familiares/", staff.contributor_add, name="contributor_add"),
    path("panel/servicios/<int:pk>/familiares/<int:contributor_id>/cobrar/", staff.contributor_push, name="staff_push"),
    path("panel/servicios/<int:pk>/familiares/<int:contributor_id>/excluir/", staff.contributor_excuse, name="contributor_excuse"),
    path("panel/servicios/<int:pk>/montos/", staff.custom_shares, name="custom_shares"),
    path("panel/servicios/<int:pk>/pago-manual/", staff.manual_payment, name="manual_payment"),
    path("panel/servicios/<int:pk>/cancelar/", staff.service_cancel, name="service_cancel"),
    path("panel/servicios/<int:pk>/sincronizar/", staff.service_sync, name="service_sync"),
    path("panel/ajustes/", staff.settings_page, name="settings"),
    path("panel/ajustes/paquetes/<int:package_id>/", staff.package_toggle, name="package_toggle"),
    path("panel/ajustes/correo-de-prueba/", staff.test_email, name="test_email"),
    path("panel/conexion/", staff.connection, name="connection"),
    path("panel/conexion/prueba/", staff.connection_test, name="connection_test"),
    path("panel/conexion/prueba/estado/", staff.connection_test_status, name="connection_test_status"),
    path("panel/conciliar/", staff.reconcile, name="reconcile"),
    path("panel/cobros/<int:request_id>/simular-pago/", staff.simulate_payment, name="simulate_payment"),
    # Integrations
    path("webhooks/pey/<str:webhook_token>/", integrations.pey_webhook, name="pey_webhook"),
    path("cron/conciliar/", integrations.cron_reconcile, name="cron_reconcile"),
]

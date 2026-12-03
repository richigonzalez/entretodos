from django.urls import include, path

urlpatterns = [
    path("", include("funerals.urls")),
]

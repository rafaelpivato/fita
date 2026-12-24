from django.urls import path
from fita.core import views
urlpatterns = [
    path("", views.index), path("healthz",views.health), path("assets/<path:name>",views.static_asset),
    path("api/session",views.session), path("api/setup",views.setup), path("api/login",views.login),
    path("api/logout",views.logout), path("api/status",views.status), path("api/jobs",views.queue),
    path("api/jobs/<uuid:identifier>/<str:name>",views.artifact),
]

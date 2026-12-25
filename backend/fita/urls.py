from django.urls import path
from fita.core import views, media_views
urlpatterns = [
    path("", views.index), path("healthz",views.health), path("assets/<path:name>",views.static_asset),
    path("api/session",views.session), path("api/setup",views.setup), path("api/login",views.login),
    path("api/logout",views.logout), path("api/status",views.status), path("api/jobs",views.queue),
    path("api/jobs/<uuid:identifier>/<str:name>",views.artifact),
    path("api/collections", media_views.collections), path("api/projects", media_views.projects),
    path("api/projects/<uuid:identifier>", media_views.project),
    path("api/projects/<uuid:identifier>/sources", media_views.upload),
    path("api/sources/<uuid:identifier>/original", media_views.original),
    path("api/edits/<uuid:identifier>/export", media_views.export_edit),
    path("api/music", media_views.music_library),
    path("api/music/<uuid:identifier>/original", media_views.music_original),
]

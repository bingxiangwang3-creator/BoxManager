from django.conf import settings
from django.urls import include, path, re_path
from django.views.generic import RedirectView
from django.views.static import serve as static_serve

urlpatterns = [
    path('box/', include('boxui.urls')),
    path('', RedirectView.as_view(url='/box/', permanent=False)),
    re_path(r'^media/(?P<path>.*)$', static_serve, {'document_root': settings.MEDIA_ROOT if hasattr(settings, 'MEDIA_ROOT') else settings.BASE_DIR / 'media'}),
]

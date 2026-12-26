from django.urls import path, re_path
from django.views.generic import RedirectView

from . import api, views

urlpatterns = [
    path('', views.home, name='home'),
    path('work', views.work, name='work'),
    path('project', views.project, name='project'),
    path('about', views.about, name='about'),
    path('service', views.service, name='service'),
    path('contact', views.contact, name='contact'),
    path('admin', views.admin, name='admin'),
    re_path(r'^(?P<name>work|about|service|contact|admin)/$', RedirectView.as_view(url='/%(name)s')),
    path('api/<slug:action>', api.handle, name='api'),
    re_path(r'^media/(?P<name>[\w-]+)\.(?P<extension>mp4|jpg|png|webp|avif)$', views.media, name='media'),
]

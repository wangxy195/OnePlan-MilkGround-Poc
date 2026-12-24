from django.urls import include, path
from poc import views as v

urlpatterns = [
    path('', include('platform_core.urls')),
    path('s/<int:pk>/', v.page, name='page'),
    path('s/<int:pk>/<str:op>/', v.action, name='action'),
    path('r/<int:pk>/xlsx/', v.export, name='export'),
]

from django.conf import settings
from django.urls import include, path
from poc import views as v

urlpatterns = [
    path('', include('platform_core.urls')),
    path('s/<int:pk>/', v.page, name='page'),
    path('s/<int:pk>/<str:op>/', v.action, name='action'),
    path('r/<int:pk>/xlsx/', v.export, name='export'),
]

# Keep customer inputs out of standard team profiles and the shared snapshot.
if settings.MILK_POSTGRES or settings.DATABASES['default']['NAME'] in {str(settings.BASE_DIR / '.oneplan' / profile / 'demo.sqlite3') for profile in ('milkground','milkdemo')}:
    from platform_core.views.milk_flow import portal
    urlpatterns.insert(0, path('', portal, name='milkground'))
    urlpatterns.insert(1, path('milkground/', portal))
    urlpatterns.insert(0, path('process/<slug:domain>/<slug:node>/', portal, name='milk_step'))
    urlpatterns.insert(0, path('policy/<slug:domain>/<slug:section>/', portal, name='milk_policy'))

"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.contrib import admin
from django.urls import path, include
from apps.users.auth_views import CookieTokenObtainPairView, logout, CookieTokenRefreshView

urlpatterns = [
    path('admin/', admin.site.urls),

    # APIs
    path('api/', include('apps.users.urls')),
    path('api/', include('apps.projects.urls')),
    path('api/', include('apps.annotations.urls')),
    path('api/', include('apps.relationships.urls')),
    path('api/', include('apps.notifications.urls')),
    path('api/', include('apps.schedules.urls')),
    path('api/', include('apps.academic.urls')),
    path('api/', include('apps.reports.urls')),
    path('api/', include('apps.audit.urls')),

    # JWT (pa las cookies)
    path('api/login/', CookieTokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('api/login/refresh/', CookieTokenRefreshView.as_view(), name='token_refresh'),
    path('api/logout/', logout, name="session_logout")
]

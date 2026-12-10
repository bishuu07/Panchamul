"""
URL configuration for panchamul project.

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
from django.conf import settings
from django.conf.urls.static import static
from django.http import JsonResponse

urlpatterns = [

     path(
        "",
        include("website.urls")
    ),
    path('', include('branding.urls')),
    path('admin/', admin.site.urls),
    path('', include('accounts.urls')),
    path('dashboard/', include('dashboard.urls')),
    path('dealers/', include('dealers.urls')),
    path( 'inventory/', include('inventory.urls')),
    path('manifest.json', lambda r : JsonResponse({"theme_color":"#8936FF",
                                                   "background_color":"#2EC6FE",
                                                   "icons":[
{"src":"/static/website/images/icon-192.png","sizes":"192x192","type":"image/png","purpose":"any"},
{"src":"/static/website/images/icon-512.png","sizes":"512x512","type":"image/png","purpose":"any"},
{"src":"/static/website/images/icon-maskable-512.png","sizes":"512x512","type":"image/png","purpose":"maskable"}],
"orientation":"any",
"display":"standalone",
"dir":"auto",
"lang":"en-US",
"name":"panchamul",
"short_name":"panchamul",
"start_url":"https://www.panchamul.com/dashboard/super/"})),
    path(
    'sales/',
    include('sales.urls')
    ),
    path(    
    'dealer-portal/',
    include('dealer_portal.urls')
    ),
    path(
    "expenses/",
    include("expenses.urls")
),
    path('fiscal/', include('fiscal.urls')),
    path('reports/', include('reports.urls')),
      
]

urlpatterns += static(
    settings.MEDIA_URL,
    document_root=settings.MEDIA_ROOT
)

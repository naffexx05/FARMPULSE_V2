from django.urls import path
from . import views

app_name = 'innovation'

urlpatterns = [
    path('innovation/', views.innovation_hub, name='hub'),
    path('satellite/', views.satellite_twin, name='satellite_twin'),
    path('ussd/', views.ussd_simulator, name='ussd_simulator'),
    path('ussd/api/', views.ussd_api, name='ussd_api'),
    path('insurance/', views.parametric_insurance, name='parametric_insurance'),
    path('advisor/', views.mlimi_advisor, name='mlimi_advisor'),
    path('advisor/chat/', views.mlimi_chat_api, name='mlimi_chat_api'),
    path('advisor/clear/', views.mlimi_clear_chat, name='mlimi_clear_chat'),
]

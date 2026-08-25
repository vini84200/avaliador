from django.urls import path

from . import views

urlpatterns = [
    path("", views.painel, name="painel"),
    path("p/<slug:slug>/instrucoes/", views.instrucoes, name="instrucoes"),
    path("p/<slug:slug>/avaliar/", views.avaliar, name="avaliar"),
    path("p/<slug:slug>/analise/", views.analise, name="analise"),
    path("p/<slug:slug>/analise/desbloquear/", views.desbloquear, name="desbloquear"),
    path("p/<slug:slug>/analise/exportar/", views.exportar, name="exportar"),
    path("p/<slug:slug>/analise/script/", views.exportar_script, name="exportar_script"),
]

@echo off
:: Servidor de impressao Zebra ZT230 — rodar no computador agro126
:: Coloque este arquivo em Inicializar do Windows ou no Agendador de Tarefas
:: para que inicie automaticamente com o Windows.
::
:: Para configurar no Agendador de Tarefas:
::   1. Abrir "Agendador de Tarefas" (taskschd.msc)
::   2. Criar tarefa → "Executar independente de logon"
::   3. Disparador: "Ao iniciar o computador"
::   4. Acao: iniciar este arquivo .bat
::   5. Marcar "Executar com privilegios mais altos" se necessario

title Servidor de Impressao Zebra SGM

:: Caminho do Python — ajuste se necessario
set PYTHON=python

:: Localiza o script no mesmo diretorio deste .bat
set SCRIPT=%~dp0sgm_print_server.py

echo Iniciando servidor de impressao...
echo Script: %SCRIPT%

:loop
%PYTHON% "%SCRIPT%"
echo Servidor encerrado. Reiniciando em 5 segundos...
timeout /t 5 /nobreak >nul
goto loop

@echo off
:: ============================================================
:: Configurador do Worker de Impressao Zebra ZT230 — SGM
:: EXECUTAR COMO ADMINISTRADOR no computador agro126
::
:: Nao precisa de porta aberta no firewall!
:: O worker so le arquivos de \\sistema\SISTEMA\...\spool\
:: ============================================================
setlocal EnableDelayedExpansion
title Configurador Worker Impressao Zebra SGM
color 0A

echo.
echo  ============================================================
echo   SGM - Configurador do Worker de Impressao Zebra
echo   Execute COMO ADMINISTRADOR no agro126
echo  ============================================================
echo.

:: ---- 1. Localizar Python ----
echo [1/5] Localizando Python...
set PYTHON=

python --version >nul 2>&1
if %errorlevel%==0 (
    for /f "delims=" %%p in ('where python 2^>nul') do (
        if not defined PYTHON set PYTHON=%%p
    )
)

if not defined PYTHON (
    for %%d in (
        "C:\Python313\python.exe"
        "C:\Python312\python.exe"
        "C:\Python311\python.exe"
        "C:\Python310\python.exe"
        "C:\Python39\python.exe"
        "C:\Python38\python.exe"
        "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
        "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
        "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
        "%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
        "%LOCALAPPDATA%\Programs\Python\Python39\python.exe"
        "%ProgramFiles%\Python313\python.exe"
        "%ProgramFiles%\Python312\python.exe"
        "%ProgramFiles%\Python311\python.exe"
        "%ProgramFiles%\Python310\python.exe"
    ) do (
        if exist %%d (
            if not defined PYTHON set PYTHON=%%~d
        )
    )
)

if not defined PYTHON (
    echo  ERRO: Python nao encontrado. Instale em python.org
    pause
    exit /b 1
)
echo   Python: %PYTHON%

:: ---- 2. Instalar pywin32 ----
echo.
echo [2/5] Instalando pywin32...
"%PYTHON%" -m pip install pywin32 --quiet --no-warn-script-location
if %errorlevel% neq 0 echo  AVISO: pip retornou erro. Continuando...

:: ---- 3. Copiar worker para pasta local ----
echo.
echo [3/5] Copiando worker para pasta local...
set DESTINO=C:\SGM_PrintWorker
if not exist "%DESTINO%" mkdir "%DESTINO%"
copy /y "\\sistema\SISTEMA\modules\manutenção\sgm_print_worker.py" "%DESTINO%\sgm_print_worker.py" >nul
if %errorlevel% neq 0 (
    echo  ERRO: Nao foi possivel copiar o worker de \\sistema\SISTEMA
    echo  Verifique se o compartilhamento esta acessivel e tente novamente.
    pause
    exit /b 1
)
echo   Worker copiado para %DESTINO%\sgm_print_worker.py

:: ---- 4. Recriar tarefa no Agendador ----
echo.
echo [4/5] Configurando Agendador de Tarefas...
schtasks /delete /tn "SGM_PrintWorker" /f >nul 2>&1
schtasks /delete /tn "SGM_PrintServer" /f >nul 2>&1

schtasks /create /tn "SGM_PrintWorker" ^
    /tr "\"%PYTHON%\" \"%DESTINO%\sgm_print_worker.py\"" ^
    /sc ONSTART ^
    /ru SYSTEM ^
    /rl HIGHEST ^
    /f

if %errorlevel%==0 (
    echo   Tarefa criada com Python: %PYTHON%
) else (
    echo  AVISO: Falha ao criar tarefa. Configure manualmente no Agendador de Tarefas.
)

:: ---- 5. Iniciar worker agora ----
echo.
echo [5/5] Iniciando worker agora...
taskkill /f /fi "WINDOWTITLE eq SGM Print Worker*" >nul 2>&1

start "SGM Print Worker" /min "%PYTHON%" "%DESTINO%\sgm_print_worker.py"

timeout /t 2 /nobreak >nul

:: Verifica se o processo esta rodando
tasklist /fi "WINDOWTITLE eq SGM Print Worker*" 2>nul | findstr /i "python" >nul
if %errorlevel%==0 (
    echo   Worker RODANDO em segundo plano.
) else (
    echo   Worker iniciado (verifique o log em %DESTINO%\print_worker.log)
)

echo.
echo  ============================================================
echo   Pronto! O worker vai imprimir automaticamente ao iniciar.
echo.
echo   Log: %DESTINO%\print_worker.log
echo   Para testar: envie uma etiqueta pelo sistema SGM
echo  ============================================================
echo.
pause

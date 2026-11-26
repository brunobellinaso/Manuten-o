@echo off
title SGM Print Server - Instalacao
cd /d "%~dp0"

echo.
echo  ============================================================
echo   SGM Print Server - Servidor de Impressao Zebra ZT230
echo  ============================================================
echo.

REM Verifica Python
python --version >nul 2>&1
if errorlevel 1 (
    echo ERRO: Python nao encontrado no agro126.
    echo Instale Python em https://www.python.org/downloads/
    pause
    exit /b
)

echo Instalando dependencias...
python -m pip install flask pywin32 --quiet

echo.
echo Iniciando servidor direto desta pasta...
echo (mantenha esta janela aberta enquanto precisar imprimir)
echo.
echo Para testar: abra http://localhost:8765/status no navegador
echo.

python "%~dp0sgm_print_server.py"

pause

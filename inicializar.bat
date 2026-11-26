@echo off
cd /d "%~dp0"
title SGM - Gestao de Manutencao Industrial

echo.
echo ============================================================
echo   SGM - Sistema de Gestao de Manutencao Industrial
echo   http://192.168.0.247:8508
echo   Redirect legado 8090 -> 8508 (QR codes antigos)
echo ============================================================
echo.

REM Usa IP fixo no portal para dispositivos que nao resolvem hostname "sistema"
set SISTEMA_PORTAL_URL=http://192.168.0.247:9000
set MANUTENCAO_SQL_SYNC_ENABLED=1

REM Se ja existe servidor na porta 8508, nao abre outro.
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8508" ^| findstr "LISTENING"') do (
    echo Ja existe um servidor SGM ativo na porta 8508. Encerrando este inicializador.
    exit /b 0
)

REM Inicia redirect legado em background apenas se a porta 8090 estiver livre.
netstat -ano | findstr ":8090" | findstr "LISTENING" >nul
if errorlevel 1 start "SGM-Redirect-8090" /min python redirect_legacy.py

:loop
echo [%date% %time%] Iniciando servidor SGM na porta 8508...
python serve.py
echo [%date% %time%] Servidor encerrado. Reiniciando em 3 segundos...
timeout /t 3 /nobreak >nul
goto loop

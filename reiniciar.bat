@echo off
title Reiniciando SGM...
echo Encerrando processo na porta 8508...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":8508 "') do (
    taskkill /PID %%a /F >nul 2>&1
)
echo Servidor encerrado. O loop do inicializar.bat vai reinicia-lo automaticamente.
timeout /t 2 /nobreak >nul
echo Pronto. Aguarde ~5 segundos e recarregue a pagina.
pause

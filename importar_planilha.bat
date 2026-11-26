@echo off
chcp 65001 >nul
title SGM — Importar Planilha de Máquinas

cd /d "%~dp0"

echo.
echo ============================================================
echo   SGM — Importar Cadastro de Máquinas.xlsx
echo ============================================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [ERRO] Python nao encontrado!
    pause
    exit /b 1
)

python importar_planilha.py

echo.
pause

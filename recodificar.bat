@echo off
chcp 65001 >nul
title SGM — Recodificação de Equipamentos
cd /d "%~dp0"

echo.
echo ============================================================
echo   SGM — Recodificação de Equipamentos (TAG Alternativa)
echo ============================================================
echo.
echo   1. Exportar planilha (gerar Excel para preencher)
echo   2. Importar planilha (ler Excel e salvar no banco)
echo   3. Sair
echo.
set /p opcao="Escolha uma opção (1, 2 ou 3): "

if "%opcao%"=="1" (
    echo.
    echo Gerando planilha...
    python recodificar_equipamentos.py exportar
    echo.
    echo Abrindo o arquivo Excel...
    start "" "recodificacao_equipamentos.xlsx"
)

if "%opcao%"=="2" (
    echo.
    echo Importando planilha...
    python recodificar_equipamentos.py importar
)

if "%opcao%"=="3" exit /b

echo.
pause

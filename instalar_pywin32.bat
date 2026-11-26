@echo off
echo ============================================================
echo  Instalando pywin32 para impressao Zebra ZT230
echo ============================================================
echo.

python -m pip install pywin32 --upgrade
if errorlevel 1 (
    echo.
    echo [ERRO] Falha ao instalar pywin32. Verifique se o Python esta no PATH.
    pause
    exit /b 1
)

echo.
echo ============================================================
echo  pywin32 instalado com sucesso!
echo  Reinicie o modulo de Manutencao pelo instalador.
echo ============================================================
pause

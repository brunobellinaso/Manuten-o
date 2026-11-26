@echo off
echo Instalando SGM para iniciar automaticamente com o Windows...
schtasks /Create ^
  /SC ONLOGON ^
  /TN "SGM_Manutencao" ^
  /TR "\"%~dp0inicializar.bat\"" ^
  /RL HIGHEST ^
  /F
echo.
echo Pronto! O servidor vai iniciar automaticamente quando voce fizer login no Windows.
echo Para remover: schtasks /Delete /TN "SGM_Manutencao" /F
pause

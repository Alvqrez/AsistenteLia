@echo off
title Lia - Iniciar con Windows
chcp 65001 >nul
:: Doble clic: Lia arrancara sola al encender la PC.
:: (Tambien puedes decirle "Lia, inicia con windows" o usar el icono de la bandeja.)
python "%~dp0inicio_windows.py" activar || py "%~dp0inicio_windows.py" activar
pause

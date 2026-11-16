@echo off
title Lia - Quitar del inicio de Windows
chcp 65001 >nul
:: Doble clic: Lia deja de arrancar sola al encender la PC.
:: (Tambien puedes decirle "Lia, no inicies con windows" o usar el icono de la bandeja.)
python "%~dp0inicio_windows.py" desactivar || py "%~dp0inicio_windows.py" desactivar
pause

@echo off
chcp 65001 >nul
setlocal
title AutoDev
rem AutoDev no Windows roda dentro do WSL (Ubuntu no Windows). Este arquivo confere o WSL e chama o lancador Linux.
where wsl >nul 2>nul
if errorlevel 1 goto semwsl
wsl echo ok >nul 2>nul
if errorlevel 1 goto semdistro
wsl --cd "%~dp0." bash ./Iniciar-AutoDev.sh %*
if errorlevel 1 pause
exit /b %errorlevel%

:semwsl
echo.
echo FALTA o WSL (Ubuntu dentro do Windows). Para instalar:
echo   1. Clique com o botao direito no menu Iniciar e abra "Terminal (Administrador)" ou "PowerShell (Administrador)".
echo   2. Digite:  wsl --install
echo   3. Reinicie o computador, abra o "Ubuntu" uma vez para criar o usuario.
echo   4. Dentro do Ubuntu rode:  sudo apt update ^&^& sudo apt install -y python3 git
echo   5. Volte e de dois cliques neste arquivo de novo.
echo Detalhes no arquivo LEIA-ME-WINDOWS.txt.
echo.
pause
exit /b 1

:semdistro
echo.
echo O WSL esta instalado, mas nao consegui usa-lo (nenhuma distribuicao Linux configurada?).
echo Abra o "Ubuntu" no menu Iniciar uma vez, crie o usuario e tente de novo.
echo.
pause
exit /b 1

@echo off
chcp 65001 >nul
setlocal
title AutoDev - testar produtos
where wsl >nul 2>nul
if errorlevel 1 (
  echo FALTA o WSL. Veja o arquivo LEIA-ME-WINDOWS.txt.
  pause
  exit /b 1
)
echo Os enderecos aparecem abaixo; abra no navegador do Windows (http://127.0.0.1:porta/). Ctrl+C desliga tudo.
wsl --cd "%~dp0." bash ./Testar-Produtos.sh %*
pause

@echo off
rem Double-click to start. The first time, it installs what the tool needs.
cd /d "%~dp0"
where node >nul 2>nul || (echo Node.js is missing. Install it from https://nodejs.org and try again. & pause & exit /b 1)
where git >nul 2>nul || (echo Git is missing. Install it from https://git-scm.com and try again. & pause & exit /b 1)
if not exist node_modules\express call npm install --no-fund --no-audit
if errorlevel 1 (pause & exit /b 1)
node server.js --open
if errorlevel 1 pause

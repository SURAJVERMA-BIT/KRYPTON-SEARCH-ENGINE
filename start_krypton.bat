@echo off
title Krypton Launch Pad
echo ============================================
echo    KRYPTON SEARCH ENGINE V3 - LAUNCHER
echo ============================================
echo.

cd /d "%~dp0"

echo Starting Spider V3 (Production Crawler)...
start "Krypton Spider V3" cmd /k python krypton_crawler.py

echo Starting Search Server...
start "Krypton Server" cmd /k python krypton_app.py

echo.
echo ============================================
echo    LAUNCH COMPLETE
echo ============================================
echo Spider:  Crawling the web...
echo Server:  http://localhost:5000
echo ============================================
pause

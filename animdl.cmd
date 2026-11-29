@echo off
setlocal
if "%~1"=="" (
    set "ANIMDL_LAUNCHER=%~dp0.venv\Scripts\animdl.exe"
    powershell.exe -NoProfile -Command "$title = Read-Host 'Anime title or provider URL'; if (!$title.Trim()) { exit }; $episode = Read-Host 'Episode or range [1]'; if (!$episode.Trim()) { $episode = '1' }; & $env:ANIMDL_LAUNCHER -x stream -r $episode -- $title; exit $LASTEXITCODE"
    pause
    exit /b
)
"%~dp0.venv\Scripts\animdl.exe" -x %*

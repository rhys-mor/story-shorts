@echo off
where uv >nul 2>nul
if errorlevel 1 goto nouv
uv run --quiet --frozen --no-dev --project "%~dp0.." story-shorts %*
exit /b %ERRORLEVEL%
:nouv
echo story-shorts needs uv ^(https://docs.astral.sh/uv/getting-started/installation/^) 1>&2
exit /b 127

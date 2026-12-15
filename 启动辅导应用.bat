@echo off
chcp 65001 >nul
setlocal
rem 作者: Niles Yang，商用必究
rem 双击启动课外辅导应用（Windows 版）：起后端（界面也由它提供），等它准备好，打开浏览器。
rem 用的时候别关标题是“课外辅导正在运行”的那个窗口；关掉它，应用就停了。
rem 这个文件存成不带签名的 UTF-8、每行用 CRLF 结尾：cmd 是按控制台当前的编码一行行读它的，
rem 所以上面第二行先把控制台切成 UTF-8。命令本身只用英文，中文只出现在提示文字里；
rem 万一哪台机器上编码不对，也只是提示显示成乱码，不影响启动。

cd /d "%~dp0"
set "PORT=8000"
set "URL=http://127.0.0.1:%PORT%/"
set "HEALTH=%URL%api/system/health"
rem 双击启动时 PATH 里常常没有 uv。把它的默认安装位置补上。
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
rem Windows 上的 Python 默认不按 UTF-8 读写文件，这里统一成 UTF-8，中文题目和知识库才不会读错。
set "PYTHONUTF8=1"

rem 健康检查用 Windows 自带的 curl（Windows 10 1803 以后的版本才有）。
where curl >nul 2>&1
if errorlevel 1 goto no_curl

rem 已经在跑（比如双击了两次）：直接打开浏览器。
curl -fs -m 2 "%HEALTH%" >nul 2>&1
if not errorlevel 1 goto already

where uv >nul 2>&1
if errorlevel 1 goto no_uv

rem 压缩包里带着构建好的界面；没有的话（比如直接拿的是源码）先构建一次。
if exist "frontend\dist\index.html" goto start
where npm >nul 2>&1
if errorlevel 1 goto no_npm
echo 第一次启动，先构建界面，要等一两分钟……
cd /d "frontend"
call npm install
if errorlevel 1 goto build_failed
call npm run build
if errorlevel 1 goto build_failed
cd /d "%~dp0"

:start
cd /d "backend"
echo.
echo 正在启动课外辅导应用……
echo 第一次启动要下载 Python 和依赖，可能要等几分钟，以后只要几秒钟。
echo 浏览器会自己打开。用的时候别关标题是“课外辅导正在运行”的那个窗口。
echo.
start "课外辅导正在运行（关掉这个窗口，应用就停了）" cmd /k uv run uvicorn app.main:build_app --factory --host 0.0.0.0 --port %PORT% --no-access-log

rem 最多等五分钟：第一次启动要下载东西。每半分钟打一行，让人知道还在等。
set /a LEFT=150
:waiting
curl -fs -m 2 "%HEALTH%" >nul 2>&1
if not errorlevel 1 goto ready
set /a LEFT-=1
if %LEFT%==0 goto late
set /a DOT=LEFT%%15
if not %DOT%==0 goto sleep
echo 还在启动，请稍候……
:sleep
timeout /t 2 /nobreak >nul
goto waiting

:ready
start "" "%URL%"
exit /b 0

:already
start "" "%URL%"
exit /b 0

:late
echo.
echo 等了五分钟还没起来。请看标题是“课外辅导正在运行”的那个窗口。
echo 它还在一行行往下滚，说明还在下载：等它停下来，再双击一次本文件，浏览器就会打开。
echo 最后几行是报错的话，把那几行拍下来留好，排错时用得上。
pause
exit /b 1

:no_curl
echo.
echo 没能启动：这台 Windows 上没有自带的 curl，版本太旧。这个应用要 Windows 10 或更新的版本。
pause
exit /b 1

:no_uv
echo.
echo 没能启动：没有找到 uv。先装它，只需装一次。
echo 打开“命令提示符”或 PowerShell，粘贴下面这一行，按回车：
echo.
echo     powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
echo.
echo 装完以后，关掉这个窗口，重新双击。
pause
exit /b 1

:no_npm
echo.
echo 没能启动：界面还没有构建，也没有找到 npm。先装 Node.js（https://nodejs.org/），再双击一次。
pause
exit /b 1

:build_failed
echo.
echo 界面没有构建成功。在 frontend 目录里跑一次 npm install 和 npm run build，看看报了什么。
pause
exit /b 1

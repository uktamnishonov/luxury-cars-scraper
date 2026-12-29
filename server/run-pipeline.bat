@echo off
REM ============================================================================
REM Luxury Cars Pipeline - Windows Task Scheduler Runner
REM ============================================================================
REM This batch file runs the pipeline on Windows using Python venv
REM Schedule this in Windows Task Scheduler to run daily at your preferred time
REM ============================================================================

setlocal enabledelayedexpansion

REM Set the project directory
set PROJECT_DIR=C:\Users\User\Desktop\rich-holding
set VENV_DIR=%PROJECT_DIR%\luxury-cars-scraper\venv
set PYTHON_EXE=%VENV_DIR%\Scripts\python.exe
set LOGS_DIR=%PROJECT_DIR%\logs

REM Create logs directory if it doesn't exist
if not exist "%LOGS_DIR%" mkdir "%LOGS_DIR%"

REM Log file (only the latest run, older runs have their own logs)
set PIPELINE_MAIN_LOG=%LOGS_DIR%\pipeline.log

echo [%date% %time%] Pipeline execution started > "%PIPELINE_MAIN_LOG%"

REM Check if venv exists
if not exist "%PYTHON_EXE%" (
    echo [%date% %time%] ERROR: Python venv not found at %PYTHON_EXE% >> "%PIPELINE_MAIN_LOG%"
    exit /b 1
)

REM Set PYTHONPATH to include the project root so imports work correctly
set PYTHONPATH=%PROJECT_DIR%;%PYTHONPATH%

REM Activate venv and run the pipeline
cd /d "%PROJECT_DIR%"
call "%VENV_DIR%\Scripts\activate.bat"
python run_pipeline.py >> "%PIPELINE_MAIN_LOG%" 2>&1

REM Log completion
echo [%date% %time%] Pipeline execution completed >> "%PIPELINE_MAIN_LOG%"
echo. >> "%PIPELINE_MAIN_LOG%"

REM Exit gracefully
exit /b 0

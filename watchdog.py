"""
Сторож ежедневного запуска: перезапускает задачу, если она упала, зависла или
не стартовала, и пишет на почту, если перезапуск не поможет.
Запускается планировщиком Windows каждые 30 минут.
"""

import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import requests

from archive import archive
from config.paths import DATA_DETAILS_DIR, DATA_DIR
from email_report import needs_retry
from parser.config.config import API_BASE_URL, API_LIST_ENDPOINT, DEFAULT_USER_AGENT

TASK = "luxury-cars-scraper"
PIPELINE_DIR = Path(__file__).resolve().parent.parent
LOGS_DIR = PIPELINE_DIR / "logs"
STATE_FILE = LOGS_DIR / "watchdog_state.json"
DUE = (8, 30)  # Запуск в 08:00, полчаса запаса
HUNG_AFTER = timedelta(minutes=45)
MAX_RESTARTS = 3
MAX_WAITS = 3  # Проверок без ответа Encar до письма, около часа
SIZE_STATE_FILE = LOGS_DIR / "watchdog_size.json"
SIZE_LIMITS_GB = (50, 100)


def powershell(command: str) -> str:
    return subprocess.run(
        ["powershell", "-NoProfile", "-Command", "$ErrorActionPreference='Stop';" + command],
        capture_output=True, text=True, errors="replace", check=True, timeout=120,
    ).stdout.strip()


def task_status():
    state, last_run = powershell(
        f"$t=Get-ScheduledTask {TASK}; \"$($t.State)|$(($t|Get-ScheduledTaskInfo).LastRunTime.ToString('s'))\""
    ).split("|")
    return state, datetime.fromisoformat(last_run)


def stop_task():
    # Дочерние процессы могут пережить остановку задачи
    powershell(
        f"Stop-ScheduledTask {TASK}; Start-Sleep 5; Get-CimInstance Win32_Process | "
        "? { $_.Name -in 'python.exe','node.exe' -and $_.CommandLine -match "
        "'run_pipeline\\.py|parser\\.main|parser\\.filtering|import-encar-data' } | "
        "% { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )


def start_task():
    powershell(f"Start-ScheduledTask {TASK}")


def pipeline_logs(now: datetime):
    """Логи запусков за сегодня, от старых к новым"""
    return sorted(LOGS_DIR.glob(f"pipeline_{now:%Y%m%d}_*.log"))


def succeeded(log: Path) -> bool:
    return not needs_retry(log.read_text("utf-8", errors="replace"))


def encar_reachable() -> bool:
    try:
        response = requests.get(
            f"{API_BASE_URL}{API_LIST_ENDPOINT}",
            params={"count": "true", "q": "And.Hidden.N._.CarType.A.", "sr": "|MileageAsc|0|1"},
            headers={"User-Agent": DEFAULT_USER_AGENT},
            timeout=30,
        )
        return response.ok and "Count" in response.json()
    except (requests.RequestException, ValueError):
        return False


def send_email(subject: str, body: str) -> bool:
    # Импорт здесь: run_pipeline при загрузке создает файл лога
    sys.path.insert(0, str(PIPELINE_DIR))
    from run_pipeline import send_email_notification

    return send_email_notification(subject, body)


def check(now: datetime) -> str:
    state = {"date": f"{now:%Y-%m-%d}", "restarts": 0, "alerts": []}
    if STATE_FILE.exists():
        saved = json.loads(STATE_FILE.read_text("utf-8"))
        if saved["date"] == state["date"]:
            state = saved

    def save():
        STATE_FILE.write_text(json.dumps(state), "utf-8")

    def alert(kind: str, body: str) -> str:
        # Одно письмо о сбое в день; неотправленное повторим в следующий раз
        if not state["alerts"] and send_email(f"Pipeline Watchdog - {kind}", body):
            state["alerts"].append(kind)
            save()
        return kind

    status, last_run = task_status()
    # Удачный ручной запуск до 08:00 не заменяет ежедневный
    logs = [p for p in pipeline_logs(now) if p.name >= f"pipeline_{now:%Y%m%d}_08"]

    hung = False
    if status == "Running":
        # Запуск мог начаться вчера, поэтому берем самый новый лог за все дни
        newest = max((p.stat().st_mtime for p in LOGS_DIR.glob("pipeline_*.log")), default=0)
        hung = now - max(last_run, datetime.fromtimestamp(newest)) > HUNG_AFTER
        if not hung:
            return "running"
    elif status == "Disabled":
        return "disabled"  # Отключена человеком
    elif (now.hour, now.minute) < DUE or any(succeeded(p) for p in logs):
        return "ok"

    if state["restarts"] >= MAX_RESTARTS:
        if hung:
            stop_task()
        return alert(
            "Gave Up",
            f"The server tried {MAX_RESTARTS + 1} times today. It tries again tomorrow at 08:00 Korean time.",
        )
    if not encar_reachable():
        state["waits"] = state.get("waits", 0) + 1
        save()
        if state["waits"] < MAX_WAITS:
            return f"waiting for Encar {state['waits']}/{MAX_WAITS}"
        return alert(
            "Encar Unreachable",
            "Encar does not answer this server. Turn the VPN off if it is on. "
            "The server tries again by itself once Encar answers, and you get an email when it works.",
        )

    if hung:
        stop_task()
    # Счетчик до запуска: сбой записи не должен дать бесконечные перезапуски
    state["restarts"] += 1
    save()
    start_task()
    return f"restarted ({'hung' if hung else 'failed or missed'}) {state['restarts']}/{MAX_RESTARTS}"


def used_gb() -> float:
    files = (p for folder in (LOGS_DIR, DATA_DIR) for p in folder.rglob("*") if p.is_file())
    return sum(p.stat().st_size for p in files) / 1024**3


def check_size() -> str:
    """Одно письмо на каждый порог; после очистки порог снова активен"""
    used = used_gb()
    passed = max((limit for limit in SIZE_LIMITS_GB if used > limit), default=0)
    alerted = json.loads(SIZE_STATE_FILE.read_text("utf-8")) if SIZE_STATE_FILE.exists() else 0
    if passed > alerted and not send_email(
        f"Pipeline Watchdog - Files over {passed} GB",
        f"Scraper logs and car data now take {used:.0f} GB. Nothing was deleted.\n{LOGS_DIR}\n{DATA_DIR}",
    ):
        return f"{used:.1f} GB, email failed"
    if passed != alerted:
        SIZE_STATE_FILE.write_text(json.dumps(passed), "utf-8")
    return f"{used:.1f} GB"


if __name__ == "__main__":
    result = check(datetime.now())
    # Перезапуск важнее, поэтому размер проверяем после него
    result += f", {check_size()}"
    if task_status()[0] == "Ready":
        try:
            result += f", {archive(LOGS_DIR, DATA_DETAILS_DIR)}"
        except Exception as e:
            result += f", archive failed: {e}"
    with open(LOGS_DIR / "watchdog.log", "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {result}\n")
    print(result)

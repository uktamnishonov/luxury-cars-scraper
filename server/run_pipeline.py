#!/usr/bin/env python3
"""
Automated Pipeline for Luxury Cars Data Processing
(Optimized for Windows + cross-platform + error handling + email notifications)

PHASES:
    1. Scrape car data from Encar.com      → cars_data_*.jsonl
    2. Filter scraped data based on rules   → filtered_cars_*.jsonl  
    3. Import filtered data to Supabase

USAGE:
    python run_pipeline.py                    # Run complete pipeline
    python run_pipeline.py --skip-scrape      # Skip scraping, filter & import
    python run_pipeline.py --skip-import      # Skip import to Supabase
    python run_pipeline.py --data-file FILE   # Use specific data file

SCHEDULING:
    # Windows Task Scheduler: Schedule task to run "python C:\path\to\run_pipeline.py"
    # Linux cron: 0 2 * * * cd /path/to/rich-holding && python run_pipeline.py

Author: Your Team
"""

import os
import sys
import subprocess
import time
import traceback
import argparse
import logging
import smtplib
import io
from pathlib import Path
from datetime import datetime
from typing import Optional, Tuple, Dict
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

# ============================================================================
# WINDOWS UTF-8 FIX
# ============================================================================
if sys.platform.startswith("win"):
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        # Already wrapped or no buffer available
        pass

# ============================================================================
# PATHS
# ============================================================================

RICH_HOLDING_DIR = Path(__file__).resolve().parent
SCRAPER_DIR      = RICH_HOLDING_DIR / "luxury-cars-scraper"
WEBSITE_DIR      = RICH_HOLDING_DIR / "rich-holding-website"
LOGS_DIR         = RICH_HOLDING_DIR / "logs"
SCRAPER_DATA_DIR = SCRAPER_DIR / "data" / "details"

PARSER_MODULE = "parser.main"
FILTER_MODULE = "parser.filtering.car_filter"

# Use current Python (handles venv correctly on all platforms)
PYTHON_EXEC = sys.executable

# ============================================================================
# LOGGING
# ============================================================================

LOGS_DIR.mkdir(exist_ok=True)
log_file = LOGS_DIR / f"pipeline_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"

class UTF8StreamHandler(logging.StreamHandler):
    """Stream handler that safely handles UTF-8 output on Windows"""
    def emit(self, record):
        try:
            msg = self.format(record)
            stream = self.stream
            stream.write(msg + self.terminator)
            self.flush()
        except Exception:
            self.handleError(record)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler(log_file, encoding="utf-8"),
        UTF8StreamHandler(sys.stdout),
    ],
)

logger = logging.getLogger(__name__)

# ============================================================================
# EMAIL CONFIGURATION
# ============================================================================

# Set these in the environment. Never commit real values: this repo is public.
EMAIL_CONFIG = {
    "enabled": True,
    "smtp_server": 'smtp.gmail.com',
    "smtp_port": 587,
    "sender_email": os.environ.get("PIPELINE_SENDER_EMAIL", ""),
    "sender_password": os.environ.get("PIPELINE_SENDER_PASSWORD", ""),
    "recipient_email": os.environ.get("PIPELINE_RECIPIENT_EMAIL", ""),
}

# ============================================================================
# HELPERS
# ============================================================================

def send_email_notification(subject: str, body: str, stats: Dict = None) -> bool:
    """Send an HTML email with pipeline status"""
    if not EMAIL_CONFIG["enabled"]:
        return True

    try:
        msg = MIMEMultipart()
        msg["From"] = EMAIL_CONFIG["sender_email"]
        msg["To"] = EMAIL_CONFIG["recipient_email"]
        msg["Subject"] = subject

        stats_html = ""
        if stats:
            stats_html = "<h3>Statistics:</h3><ul>"
            for key, value in stats.items():
                stats_html += f"<li><b>{key}:</b> {value}</li>"
            stats_html += "</ul>"

        html = f"""
        <html><body style="font-family:Arial;line-height:1.6;">
            <h2>🚗 Luxury Cars Pipeline</h2>
            <p>{body}</p>
            {stats_html}
        </body></html>
        """
        # Nicer email; the plain one above is the fallback
        try:
            sys.path.append(str(SCRAPER_DIR))
            import email_report
            email = email_report.build(subject, body, stats, SCRAPER_DATA_DIR, log_file)
            if email is None:
                logger.info("Email held: the watchdog retries first and sends it if that does not help")
                return True
            nice_subject, html = email
            msg.replace_header("Subject", nice_subject)
        except Exception as e:
            logger.error(f"Email design failed, sending the plain one: {e}")
        msg.attach(MIMEText(html, "html"))

        with smtplib.SMTP(EMAIL_CONFIG["smtp_server"], EMAIL_CONFIG["smtp_port"]) as server:
            server.starttls()
            server.login(EMAIL_CONFIG["sender_email"], EMAIL_CONFIG["sender_password"])
            server.send_message(msg)

        logger.info(f"✅ Email sent: {subject}")
        return True
    except Exception as e:
        logger.error(f"❌ Email failed: {e}")
        return False


def run_command(cmd: list, cwd: Optional[Path] = None, desc: str = "") -> Tuple[bool, str]:
    """Run command and capture live output with proper encoding handling"""
    if desc:
        logger.info(f"🚀 {desc}")
        logger.info(f"   CMD: {' '.join(str(c) for c in cmd)}")

    output_lines = []
    try:
        # Ensure PYTHONPATH includes scraper directory for module imports
        env = os.environ.copy()
        pythonpath = env.get("PYTHONPATH", "")
        if str(SCRAPER_DIR) not in pythonpath:
            env["PYTHONPATH"] = f"{SCRAPER_DIR}{os.pathsep}{pythonpath}"
        
        # Force UTF-8 encoding for subprocess output (fixes cp949 codec errors)
        env["PYTHONIOENCODING"] = "utf-8:replace"

        process = subprocess.Popen(
            cmd,
            cwd=cwd or RICH_HOLDING_DIR,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='replace',
            bufsize=1,
            env=env,
        )

        for line in process.stdout:
            line = line.rstrip()
            output_lines.append(line)
            logger.info(f"   {line}")

        returncode = process.wait()

        if returncode == 0:
            logger.info(f"✅ {desc} - Success")
        else:
            logger.error(f"❌ {desc} - Failed (exit code {returncode})")

        return returncode == 0, "\n".join(output_lines)

    except Exception as e:
        logger.error(f"❌ Command failed: {e}")
        return False, str(e)


def count_jsonl_records(file_path: Path) -> int:
    """Count records in JSONL file"""
    try:
        if not file_path.exists():
            return 0
        return sum(1 for line in open(file_path, encoding="utf-8") if line.strip())
    except Exception as e:
        logger.error(f"Error counting records: {e}")
        return 0

# ============================================================================
# PHASES
# ============================================================================

def scrape_encar_data() -> Optional[Path]:
    """Phase 1: Scrape vehicles from Encar.com"""
    logger.info("=" * 70)
    logger.info("🕷️  PHASE 1: SCRAPING ENCAR DATA")
    logger.info("=" * 70)

    start_time = datetime.now().timestamp()

    success, _ = run_command(
        cmd=[PYTHON_EXEC, "-m", PARSER_MODULE, "--mode", "full"],
        cwd=SCRAPER_DIR,
        desc="Scraping Encar vehicles",
    )

    if not success:
        logger.error("Scraping phase failed")
        return None

    time.sleep(2)  # Wait for file write to complete

    # Find newest cars_data file created after start_time
    files = sorted(
        [f for f in SCRAPER_DATA_DIR.glob("cars_data_*.jsonl") 
         if f.stat().st_mtime >= start_time],
        key=lambda x: x.stat().st_mtime,
        reverse=True,
    )

    if not files:
        logger.error("❌ No scraped data file found")
        return None

    scraped_file = files[0]
    record_count = count_jsonl_records(scraped_file)
    logger.info(f"✅ Scraped: {scraped_file.name} ({record_count} records)")
    
    return scraped_file


def filter_cars_data(input_file: Path) -> Optional[Path]:
    """Phase 2: Filter vehicles based on configured rules"""
    logger.info("=" * 70)
    logger.info("🔍 PHASE 2: FILTERING DATA")
    logger.info("=" * 70)

    if not input_file.exists():
        logger.error(f"❌ Input file not found: {input_file}")
        return None

    start_time = datetime.now().timestamp()

    success, _ = run_command(
        cmd=[PYTHON_EXEC, "-m", FILTER_MODULE, str(input_file)],
        cwd=SCRAPER_DIR,
        desc="Filtering vehicles",
    )

    if not success:
        logger.error("Filtering phase failed")
        return None

    # Find newest filtered_cars file created after start_time
    files = sorted(
        [f for f in SCRAPER_DATA_DIR.glob("filtered_cars_*.jsonl") 
         if f.stat().st_mtime >= start_time],
        key=lambda x: x.stat().st_mtime,
        reverse=True,
    )

    if not files:
        logger.error("❌ No filtered data file found")
        return None

    filtered_file = files[0]
    record_count = count_jsonl_records(filtered_file)
    logger.info(f"✅ Filtered: {filtered_file.name} ({record_count} records)")
    
    return filtered_file


def import_to_supabase(filtered_file: Path) -> bool:
    """Phase 3: Import filtered vehicles to Supabase"""
    logger.info("=" * 70)
    logger.info("📤 PHASE 3: IMPORTING TO SUPABASE")
    logger.info("=" * 70)

    if not filtered_file.exists():
        logger.error(f"❌ Filtered file not found: {filtered_file}")
        return False

    success, _ = run_command(
        cmd=["node", "scripts/import-encar-data.js", str(filtered_file), "--clear"],
        cwd=WEBSITE_DIR,
        desc="Importing to Supabase",
    )

    if success:
        logger.info("✅ Supabase import completed")
    
    return success

# ============================================================================
# MAIN
# ============================================================================

def run_pipeline(skip_scrape=False, skip_import=False, data_file=None) -> Dict:
    """Run the complete pipeline and return statistics"""
    stats = {
        "start_time": datetime.now().isoformat(),
        "scraped_records": 0,
        "filtered_records": 0,
        "import_status": "skipped",
        "overall_status": "failed",
    }

    try:
        logger.info("=" * 70)
        logger.info(f"✨ PIPELINE STARTED - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        logger.info(f"Python: {PYTHON_EXEC}")
        logger.info(f"Platform: {sys.platform}")
        logger.info("=" * 70)

        # PHASE 1: SCRAPE
        if skip_scrape:
            if not data_file:
                logger.error("❌ --skip-scrape requires --data-file")
                return stats
            scraped = Path(data_file)
            if not scraped.exists():
                logger.error(f"❌ Data file not found: {data_file}")
                return stats
        else:
            scraped = scrape_encar_data()
            if not scraped:
                send_email_notification(
                    "Pipeline Failed - Scraping",
                    "Scraping phase failed. Check logs.",
                    stats
                )
                return stats

        stats["scraped_records"] = count_jsonl_records(scraped)

        # PHASE 2: FILTER
        filtered = filter_cars_data(scraped)
        if not filtered:
            send_email_notification(
                "Pipeline Failed - Filtering",
                "Filtering phase failed. Check logs.",
                stats
            )
            return stats

        stats["filtered_records"] = count_jsonl_records(filtered)

        # PHASE 3: IMPORT
        if not skip_import:
            if not import_to_supabase(filtered):
                send_email_notification(
                    "Pipeline Failed - Import",
                    "Supabase import failed. Check logs.",
                    stats
                )
                return stats
            stats["import_status"] = "success"

        # SUCCESS!
        stats["overall_status"] = "success"
        stats["end_time"] = datetime.now().isoformat()

        logger.info("=" * 70)
        logger.info("✅ PIPELINE COMPLETED SUCCESSFULLY")
        logger.info("=" * 70)
        logger.info(f"Scraped vehicles: {stats['scraped_records']}")
        logger.info(f"Filtered vehicles: {stats['filtered_records']}")
        logger.info(f"Supabase import: {stats['import_status'].upper()}")

        send_email_notification(
            "Pipeline Completed Successfully",
            f"All phases completed. {stats['filtered_records']} vehicles imported.",
            stats
        )

        return stats

    except Exception as e:
        logger.error(f"❌ Pipeline error: {traceback.format_exc()}")
        stats["error"] = str(e)
        send_email_notification(
            "Pipeline Failed - Unexpected Error",
            f"Error: {e}",
            stats
        )
        return stats


def main():
    parser = argparse.ArgumentParser(
        description="Luxury Cars Data Pipeline"
    )
    parser.add_argument(
        "--skip-scrape",
        action="store_true",
        help="Skip scraping phase"
    )
    parser.add_argument(
        "--skip-import",
        action="store_true", 
        help="Skip Supabase import"
    )
    parser.add_argument(
        "--data-file",
        type=str,
        help="Use specific data file (requires --skip-scrape)"
    )

    args = parser.parse_args()

    stats = run_pipeline(
        skip_scrape=args.skip_scrape,
        skip_import=args.skip_import,
        data_file=args.data_file,
    )

    sys.exit(0 if stats["overall_status"] == "success" else 1)


if __name__ == "__main__":
    main()

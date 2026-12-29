"""
Сжимает старые логи и данные запусков и удаляет отфильтрованные копии.
Оригинал удаляется только после проверки. Вызывается из watchdog.py.
"""

import gzip
import hashlib
import shutil
import time
from pathlib import Path

KEEP_SECONDS = 24 * 3600  # Свежие файлы нужны текущему запуску


def _open(path: Path):
    return gzip.open(path, "rb") if path.suffix == ".gz" else open(path, "rb")


def _digest(path: Path) -> str:
    with _open(path) as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def compress(path: Path):
    target = path.with_name(path.name + ".gz")
    partial = path.with_name(path.name + ".part.gz")
    with open(path, "rb") as source, gzip.open(partial, "wb", compresslevel=6) as f:
        shutil.copyfileobj(source, f, 1024 * 1024)
    if _digest(partial) != _digest(path):
        partial.unlink()
        raise OSError(f"{path.name}: сжатая копия не совпала")
    partial.replace(target)
    path.unlink()


def is_copy(filtered: Path, sources: list) -> bool:
    """True, если каждая строка есть в полном файле того же запуска"""
    stamp = filtered.name[len("filtered_cars_"):][:15]
    older = [p for p in sources if p.name[len("cars_data_"):][:15] <= stamp]
    if not older:
        return False
    with _open(max(older, key=lambda p: p.name)) as f:
        known = {hashlib.md5(line.strip()).digest() for line in f}
    with open(filtered, "rb") as f:
        return all(hashlib.md5(line.strip()).digest() in known for line in f)


def archive(logs_dir: Path, details_dir: Path) -> str:
    def old(folder: Path, pattern: str):
        limit = time.time() - KEEP_SECONDS
        return [p for p in sorted(folder.glob(pattern)) if p.stat().st_mtime < limit]

    removed = compressed = kept = 0
    sources = [*details_dir.glob("cars_data_*.jsonl"), *details_dir.glob("cars_data_*.jsonl.gz")]
    for path in old(details_dir, "filtered_cars_*.jsonl"):
        if is_copy(path, sources):
            path.unlink()
            removed += 1
        else:
            compress(path)
            kept += 1
    for path in old(details_dir, "cars_data_*.jsonl") + old(logs_dir, "pipeline_*.log"):
        compress(path)
        compressed += 1
    return f"copies removed {removed}, compressed {compressed + kept}"

#!/usr/bin/env python3
"""Запуск по одному процессу NEURO на каждую GPU с общей остановкой по Ctrl+C."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time


GRACE_SECONDS = 12.0
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")
_OUTPUT = threading.Lock()
# Native Monitor::log_line. Keep telemetry even when an unknown diagnostic
# follows it. Never forward an arbitrary ASCII error, URL or account field.
_PROGRESS = re.compile(
    r"^\d+:\d\d:\d\d  (?:Запуск|подключение|авторизация|ошибка|остановка|"
    r"ВХОД ВЫПОЛНЕН  /  ждём задание|ПОВТОР  /  интервал \d+ с|"
    r"ПАУЗА(?: / (?:инференс|нет сигнала))?|МАЙНИНГ(?: / допуск [\d.]+%)?)"
    r"  [\d.]+ TH/s  [\d.]+ попыток/с  заданий \d+(?:  сложность [\d.]+)?"
    r"  отправлено \d+  принято \d+  отклонено \d+"
    r"(?: +GPU \d+%)?(?: +\d+ °C)?(?: +\d+ Вт)?(?: +VRAM [\d.]+ / [\d.]+ ГиБ)?")
_SUMMARY = re.compile(
    r"Сеанс завершён\. Заданий \d+, попыток \d+, тайлов \d+, найдено \d+, отправлено \d+, "
    r"принято \d+, отклонено \d+, устарело \d+, без ответа \d+\.")


def devices(text):
    values = [part.strip() for part in text.split(",")]
    if any(not re.fullmatch(r"[0-9]{1,10}", p) or int(p) > 2**31 - 1 for p in values):
        raise argparse.ArgumentTypeError("Нужны номера GPU через запятую, например 0,1,2,3")
    return list(dict.fromkeys(map(int, values)))


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--miner", required=True, type=Path, help="Исполняемый файл NEURO")
    parser.add_argument("--config", required=True, type=Path, help="Профиль майнера для CUDA")
    parser.add_argument("--devices", required=True, type=devices, help="Номера GPU, например 0,1,2,3")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--state", help="Общий файл состояния или путь с подстановкой {device}")
    mode.add_argument("--standalone", action="store_true", help="Без контроля нагрузки инференса")
    parser.add_argument("--release-context", action="store_true", help="Выгружать контекст при длительной паузе")
    panel = parser.add_mutually_exclusive_group()
    panel.add_argument("--wide", action="store_true", help="Панель 1024×8192 для профиля 1024×1024")
    panel.add_argument("--compact", action="store_true",
                       help="Панель 1536×5120 для профиля 1024×1024 с --state или --standalone --batch")
    parser.add_argument("--batch", action="store_true", help="Серия попыток CUDA, только с --standalone")
    args = parser.parse_args(argv)
    if args.batch and (args.state is not None or args.release_context):
        parser.error("--batch требует --standalone без --release-context")
    if args.release_context and not args.state:
        parser.error("--release-context требует --state")
    args.miner = args.miner.absolute()
    args.config = args.config.absolute()
    if not args.miner.is_file() or (os.name == "nt" and args.miner.suffix.lower() != ".exe"):
        parser.error("Укажите исполняемый файл майнера")
    if args.state is not None:
        rest = args.state.replace("{device}", "")
        if not args.state.strip() or "{" in rest or "}" in rest:
            parser.error("В пути --state разрешена только подстановка {device}")
    try:
        if not args.config.is_file():
            raise ValueError
        with args.config.open("rb") as stream:
            data = stream.read(8193)
        if len(data) > 8192:
            raise ValueError
        config = json.loads(data)
        if not isinstance(config, dict) or config.get("backend", "cuda") != "cuda":
            raise ValueError
    except (OSError, ValueError, RecursionError):
        parser.error("Проверьте доступность и формат профиля. Для флота нужен backend cuda")
    # Match the native defaults. Only the miner applies panel and per-GPU
    # journal suffixes, so the owner's profile is passed through unchanged.
    shape = config.get("rows", 1024), config.get("cols", 1024)
    if args.wide or args.compact or args.batch or shape == (1536, 5120):
        if any(type(d) is not int for d in shape):
            parser.error("Размеры панели в профиле должны быть целыми числами")
    if args.wide or args.compact:
        if shape != (1024, 1024):
            parser.error("--wide и --compact требуют исходного профиля 1024×1024")
        shape = (1024, 8192) if args.wide else (1536, 5120)
    if args.batch and shape not in ((1024, 8192), (1536, 5120)):
        parser.error("--batch требует панели 1024×8192 или 1536×5120")
    if shape == (1536, 5120) and args.standalone and not args.batch:
        parser.error("Для автономной панели 1536×5120 нужен --batch")
    return args


def status(device, message):
    with _OUTPUT:
        try:
            print(f"[GPU {device}] {message}", flush=True)
        except (OSError, UnicodeError):
            # A closed output pipe must not interrupt cleanup of another GPU.
            pass


def relay(device, pipe):
    # The native pipe UI emits status and totals without account or job details.
    # Do not echo arbitrary stderr, config errors, paths or an exception payload.
    with pipe:
        while raw := pipe.readline(8192):
            if len(raw) == 8192:
                while raw and not raw.endswith(b"\n"):
                    raw = pipe.readline(8192)
                continue
            text = _ANSI.sub("", raw.decode("utf-8", "replace")).strip()
            if not text or not text.isprintable():
                continue
            progress = _PROGRESS.match(text)
            if progress:
                reason = text[progress.end():].strip()
                if reason and not re.fullmatch(r"[А-Яа-яЁё .]+(?:TLS)?", reason):
                    reason = "Ошибка майнера"
                status(device, progress[0] + ("  " + reason if reason else ""))
            elif _SUMMARY.fullmatch(text):
                status(device, text)
            else:
                for prefix in ("Нет такого GPU.", "Не удалось опросить GPU.",
                               "Не удалось открыть журнал.", "В этой сборке нет CUDA.",
                               "Вычисления остановлены.", "Запуск прерван."):
                    if text.startswith(prefix):
                        status(device, prefix)
                        break


def launch(command):
    return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, start_new_session=os.name != "nt",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def wait_group(children, seconds):
    deadline = time.monotonic() + seconds
    while any(p.poll() is None for p in children.values()) and time.monotonic() < deadline:
        time.sleep(0.05)


def shutdown(children, stop_file):
    # One private marker, one deadline for all devices. Never signal a process
    # by image name, GPU index, process group or a PID from another session.
    if any(p.poll() is None for p in children.values()):
        try:
            stop_file.touch(exist_ok=False)
        except OSError:
            print("Не удалось создать файл остановки", file=sys.stderr)
            if os.name != "nt":
                for child in children.values():
                    if child.poll() is None:
                        try:
                            child.terminate()  # Native SIGTERM handler also requests a clean stop.
                        except OSError:
                            pass
        if stop_file.is_file() or os.name != "nt":
            wait_group(children, GRACE_SECONDS)
    forced = False
    for device, child in children.items():
        if child.poll() is None:
            forced = True
            try:
                child.kill()
            except OSError:
                pass
            status(device, "Истёк срок штатной остановки. Запрошено принудительное завершение")
    wait_group(children, 2.0)
    return forced


def main(argv=None):
    args = arguments(argv)
    interrupted = 0

    def interrupt(signum, _frame):
        # A signal can arrive between Popen returning and registering its handle.
        nonlocal interrupted
        interrupted = signum

    children = {}
    readers = []
    result = 0
    with ExitStack() as stack:
        for name in ("SIGINT", "SIGTERM", "SIGBREAK", "SIGHUP"):
            if hasattr(signal, name):
                sig = getattr(signal, name)
                stack.callback(signal.signal, sig, signal.signal(sig, interrupt))
        stop_file = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="neuro-fleet-"))) / "stop"
        try:
            print("Нажмите Ctrl+C для остановки всех майнеров этой группы", flush=True)
            for device in args.devices:
                if interrupted or any(p.poll() is not None for p in children.values()):
                    break
                command = [args.miner, "--config", args.config, "--device", str(device),
                           "--journal-per-device", "--stop-file", stop_file]
                if args.wide:
                    command.append("--wide")
                if args.compact:
                    command.append("--compact")
                if args.batch:
                    command.append("--batch")
                if args.state is not None:
                    command.extend(["--inference-state", args.state.replace("{device}", str(device))])
                if args.release_context:
                    command.append("--release-context")
                child = children[device] = launch(command)
                status(device, "Запуск с контролем инференса" if args.state else "Автономный запуск")
                reader = threading.Thread(target=relay, args=(device, child.stdout), daemon=True)
                reader.start()
                readers.append(reader)
            while not interrupted and all(p.poll() is None for p in children.values()):
                time.sleep(0.1)
        except KeyboardInterrupt:
            interrupted = signal.SIGINT
        except (OSError, RuntimeError, ValueError):
            result = 1
            print("Не удалось запустить группу майнеров", file=sys.stderr)
        finally:
            if shutdown(children, stop_file):
                result = 1
            for reader in readers:
                reader.join(timeout=1)
            for device, child in children.items():
                code = child.poll()
                if code is None:
                    status(device, "Завершение не подтверждено")
                    result = 1
                else:
                    status(device, f"Завершён с кодом {code}")
                    if code and not result:
                        result = code if 0 < code < 126 else 1
    return 128 + interrupted if interrupted else result


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())

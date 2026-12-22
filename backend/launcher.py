import argparse
import json
import socket
import sqlite3
import subprocess
import sys
import time
import webbrowser
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from backend.database import ROOT, database_path
from backend.preupgrade_backup import backup_before_update

HOST = '127.0.0.1'


def wait_for_june(port: int, seconds: float) -> bool:
    opener = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with opener.open(f'http://{HOST}:{port}/api/health', timeout=1) as response:
                health = json.load(response)
            with opener.open(f'http://{HOST}:{port}/openapi.json', timeout=1) as response:
                schema = json.load(response)
            if health.get('database') == 'ready' and schema.get('info', {}).get('title') == 'June OMS':
                return True
        except (URLError, OSError, ValueError, AttributeError):
            pass
        time.sleep(0.25)
    return False


def port_in_use(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex((HOST, port)) == 0


def launch(port: int, open_browser: bool) -> str:
    url = f'http://{HOST}:{port}/'
    if port_in_use(port):
        if not wait_for_june(port, 3):
            raise RuntimeError(f'Cổng {port} đang được tiến trình khác sử dụng hoặc June OMS chưa sẵn sàng.')
    else:
        if not (ROOT / 'frontend' / 'dist' / 'index.html').is_file():
            raise RuntimeError('Chưa có bản build giao diện. Hãy chạy npm run build trong frontend.')
        try:
            snapshot = backup_before_update(database_path())
        except (OSError, ValueError, sqlite3.Error) as error:
            print(f'Cảnh báo sao lưu trước nâng cấp thất bại ({type(error).__name__}).', file=sys.stderr)
        else:
            if snapshot is not None:
                print(f'Đã tạo bản sao trước khi nâng cấp tại {snapshot}.')
        subprocess.run([sys.executable, '-m', 'alembic', '-c', 'backend/alembic.ini', 'upgrade', 'head'],
                       cwd=ROOT, check=True)
        logs = ROOT / 'data'
        logs.mkdir(exist_ok=True)
        log = logs / 'launcher-uvicorn.log'
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        with log.open('ab') as output:
            process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'backend.main:app', '--host', HOST, '--port', str(port)],
                                       cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                       creationflags=flags)
        if not wait_for_june(port, 15) or process.poll() is not None:
            raise RuntimeError(f'Không khởi động được June OMS. Kiểm tra nhật ký tại {log}.')
    if open_browser:
        webbrowser.open(url)
    return url


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description='Mở June OMS trên máy tính local.')
    parser.add_argument('--port', type=int, default=8000, metavar='PORT')
    parser.add_argument('--no-browser', action='store_true')
    arguments = parser.parse_args()
    if not 1 <= arguments.port <= 65535:
        parser.error('Cổng phải từ 1 đến 65535.')
    try:
        print(launch(arguments.port, not arguments.no_browser))
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()

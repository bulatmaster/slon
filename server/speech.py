#!/usr/bin/env python3
"""Shared desktop and phone speech worker. No shell, clipboard or desktop session."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CONFIG = Path.home() / '.config/slon/speech.json'
MODEL = Path.home() / '.local/share/whisper-models/ggml-small-q5_1.bin'
DIGEST = 'ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb'
URL = 'https://huggingface.co/ggerganov/whisper.cpp/resolve/main/' + MODEL.name


def settings():
    if CONFIG.exists():
        return json.loads(CONFIG.read_text())
    legacy = Path.home() / '.config/dictate/groq.key'
    if legacy.is_file() and (Path.home() / '.local/bin/dictate').is_file():
        return {'mode': 'hybrid', 'key': legacy.read_text().strip()}
    return {'mode': 'local', 'key': ''}


def save(data):
    mode = data['mode']
    key = data.get('key', '').strip() or settings()['key']
    if mode not in ('local', 'cloud', 'hybrid'):
        raise ValueError('Неизвестный режим диктовки')
    if mode == 'local':
        key = ''
    elif not key or not key.isascii() or not key.isprintable() or ' ' in key:
        raise ValueError('Укажите ключ Groq')
    CONFIG.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=CONFIG.parent, mode='w', delete=False) as out:
        json.dump(dict(mode=mode, key=key), out)
    os.replace(out.name, CONFIG)


def download():
    MODEL.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=MODEL.parent) as tmp:
        path = Path(tmp) / MODEL.name
        subprocess.run(['curl', '-q', '-fsSL', '--proto', '=https', '--max-time', '600',
                        '--retry', '1', URL, '-o', str(path)], check=True)
        with path.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != DIGEST:
                raise ValueError('Контрольная сумма модели не совпала')
        os.replace(path, MODEL)


def cloud(wav, key):
    # Keep the bearer token out of command lines and logs.
    return subprocess.run(['curl', '-q', '-fsS', '--max-time', '15', '-H', '@-',
        '-F', 'file=@recording.wav', '-F', 'model=whisper-large-v3-turbo',
        '-F', 'language=ru', '-F', 'response_format=text',
        '-F', 'prompt=Привет! Как дела? Давай начнём, хорошо.',
        'https://api.groq.com/openai/v1/audio/transcriptions'],
        cwd=wav.parent, input='Authorization: Bearer ' + key + '\n',
        text=True, capture_output=True, check=True, timeout=17).stdout.strip()


def recognize(wav, config):
    if config['mode'] in ('hybrid', 'cloud'):
        try:
            text = cloud(wav, config['key'])
            if text:
                return text
        except (OSError, subprocess.SubprocessError):
            pass
        if config['mode'] == 'cloud':
            raise ValueError('Groq недоступен. Проверьте сеть и ключ в настройках диктовки')
    binary = ROOT / 'bin/whisper-cli'
    engine = str(binary) if binary.is_file() else shutil.which('whisper-cli')
    if not engine or not MODEL.is_file():
        raise ValueError('Установите Whisper и скачайте модель в настройках диктовки SLON')
    return subprocess.run([engine, '-m', str(MODEL), '-f', str(wav), '-l', 'ru',
        '-bs', '1', '-bo', '1', '-nt', '-t', str(min(8, os.cpu_count() or 2))],
        capture_output=True, text=True, check=True, timeout=68).stdout.strip()


def transcribe(source):
    with tempfile.TemporaryDirectory(prefix='slon-audio-') as tmp:
        wav = Path(tmp) / 'recording.wav'
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-protocol_whitelist', 'file',
                        '-f', 'mov', '-i', str(source), '-vn', '-ac', '1', '-ar', '16000',
                        '-fs', '24000000', str(wav)], timeout=5, capture_output=True, check=True)
        if wav.stat().st_size >= 24000000:
            raise ValueError('Запись слишком длинная')
        audio = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(wav),
            '-af', 'silenceremove=start_periods=1:start_duration=0.12:start_threshold=-48dB',
            '-frames:a', '1', '-f', 's16le', '-'], capture_output=True, check=True, timeout=4)
        if not audio.stdout:
            raise ValueError('В записи тишина')
        text = ' '.join(recognize(wav, settings()).split())
        if len(text) < 2 or text.lower().rstrip('.!…') in (
                'продолжение следует', 'спасибо за просмотр', 'подписывайтесь на канал',
                'thanks for watching', 'thank you for watching'):
            raise ValueError('Речь в записи не распознана')
        return text


if __name__ == '__main__':
    try:
        action = sys.argv[1]
        if action == 'transcribe':
            print(transcribe(sys.argv[2]))
        elif action == 'download':
            download()
        elif action == 'save':
            save(json.load(sys.stdin))
        elif action != 'status':
            raise ValueError('Неизвестная команда')
        if action != 'transcribe':
            data = settings()
            print(json.dumps(dict(mode=data['mode'], hasKey=bool(data['key']), model=MODEL.is_file())))
    except (OSError, subprocess.SubprocessError, KeyError, ValueError) as error:
        print(str(error) if type(error) is ValueError else 'Ошибка обработки аудио или загрузки модели', file=sys.stderr)
        sys.exit(1)

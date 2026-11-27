# Clipper — нарезка видео на вертикальные шортсы

Пайплайн: **Whisper** (транскрипция) → **LLM Mistral** (поиск ярких моментов) → **FFmpeg** (вертикальный кроп 9:16 с размытым фоном + вшитые сабы).

## Установка

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # вставь свой MISTRAL_API_KEY
```

Нужен системный **ffmpeg** (`apt install ffmpeg` / `brew install ffmpeg`).

## Использование

```bash
python -m clipper stream_recording.mp4 -o output --max-clips 6 --language ru
```

Результат в `output/`: клипы `1080x1920` с сабами + `clips.json` с таймкодами и названиями.

### Опции

| Флаг | По умолчанию | Описание |
|---|---|---|
| `-o` | `output` | папка результата |
| `--max-clips` | 6 | сколько клипов нарезать |
| `--min-len` / `--max-len` | 15 / 60 | длительность клипа в секундах |
| `--whisper-model` | `small` | tiny / base / small / medium / large-v3 |
| `--language` | авто | код языка аудио, напр. `ru` |
| `--no-subs` | — | не вшивать сабы |

## Как это работает

1. `transcribe.py` — faster-whisper транскрибирует видео с таймкодами.
2. `highlights.py` — транскрипт с таймкодами уходит в Mistral LLM, который возвращает JSON с лучшими моментами (старт, конец, заголовок).
3. `cutter.py` — FFmpeg нарезает моменты: оригинал 16:9 по центру, размытая копия как фон 1080x1920, сабы из транскрипта вшиваются в картинку.
4. `pipeline.py` — склеивает шаги и пишет `clips.json`.

## Следующие шаги (MVP → сайт)

- Очередь задач: Redis + BullMQ/Celery, воркеры запускают этот пайплайн.
- Веб-интерфейс: загрузка/VOD-ссылка, статус обработки, галерея клипов, скачивание.
- Приём живых стримов: nginx-rtmp / MediaMTX пишет поток сегментами, по окончании — в пайплайн.
- Автопубликация: TikTok Content Posting API, YouTube Data API (Shorts).

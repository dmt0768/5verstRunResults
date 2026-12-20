from flask import Flask, request, jsonify
import telebot
import threading
import requests
import time
import os
from datetime import datetime, timedelta, timezone
from ThisRunStat import *

app = Flask(__name__)

# Путь к файлу с токеном
TOKEN_FILE = '/etc/secrets/key'
TELEGRAM_TEXT_LIMIT = 4096


def read_token():
    try:
        with open(TOKEN_FILE, 'r') as f:
            return f.read().strip()
    except FileNotFoundError:
        print(f"Файл с токеном не найден: {TOKEN_FILE}")
        return None


TOKEN = read_token()
if not TOKEN:
    raise ValueError("Не удалось загрузить токен бота")

bot = telebot.TeleBot(TOKEN)
RENDER_URL = (
    os.getenv('RENDER_URL', 'https://fiveverstrunresults.onrender.com')
    or 'https://fiveverstrunresults.onrender.com'
)


def _utf16_length(text):
    return sum(2 if ord(char) > 0xFFFF else 1 for char in text)


def split_message_text(text, limit=TELEGRAM_TEXT_LIMIT):
    """Разбивает текст на части, которые помещаются в одно сообщение Telegram."""
    if not text:
        return []

    if _utf16_length(text) <= limit:
        return [text]

    chunks = []
    current = []
    current_length = 0

    def flush():
        nonlocal current, current_length
        if current:
            chunks.append(''.join(current))
            current = []
            current_length = 0

    for line in text.splitlines(keepends=True):
        line_length = _utf16_length(line)
        if line_length > limit:
            flush()
            piece = []
            piece_length = 0
            for char in line:
                char_length = 2 if ord(char) > 0xFFFF else 1
                if piece_length + char_length > limit:
                    chunks.append(''.join(piece))
                    piece = []
                    piece_length = 0
                piece.append(char)
                piece_length += char_length
            if piece:
                chunks.append(''.join(piece))
            continue

        if current_length + line_length > limit:
            flush()
        current.append(line)
        current_length += line_length

    flush()
    return chunks


def _send_text(message, text):
    try:
        bot.reply_to(message, text)
        return True
    except Exception as e:
        print(f"Ошибка отправки сообщения: {e}")
        return False


def _send_long_text(message, text):
    for chunk in split_message_text(text):
        if not _send_text(message, chunk):
            break


def _parse_hour(value, default):
    try:
        hour = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if 0 <= hour <= 23:
        return hour
    return default


# Ночью (по Москве) не пингуем — сервис спит, днём пингуем каждые 5 минут.
PING_DAY_INTERVAL = 300
PING_NIGHT_START_HOUR = _parse_hour(os.getenv('PING_NIGHT_START_HOUR'), 0)
PING_NIGHT_END_HOUR = _parse_hour(os.getenv('PING_NIGHT_END_HOUR'), 8)
MSK = timezone(timedelta(hours=3))


def is_night_time(now=None):
    if PING_NIGHT_START_HOUR == PING_NIGHT_END_HOUR:
        return False
    now = now or datetime.now(MSK)
    hour = now.astimezone(MSK).hour
    if PING_NIGHT_START_HOUR < PING_NIGHT_END_HOUR:
        return PING_NIGHT_START_HOUR <= hour < PING_NIGHT_END_HOUR
    return hour >= PING_NIGHT_START_HOUR or hour < PING_NIGHT_END_HOUR


def ping():
    while True:
        if is_night_time():
            time.sleep(PING_DAY_INTERVAL)
            continue
        try:
            requests.get(RENDER_URL, timeout=10)
            print("Ping выполнен успешно")
        except Exception as e:
            print(f"Ошибка ping: {e}")
        time.sleep(PING_DAY_INTERVAL)


def start_ping_thread():
    if os.getenv('DISABLE_PING', '').strip().lower() in ('1', 'true', 'yes'):
        return
    threading.Thread(target=ping, daemon=True).start()


# В продакшене приложение запускается через gunicorn (см. Procfile), поэтому
# поток ping нужно запускать при импорте модуля, а не только в __main__.
start_ping_thread()


def build_report(start):
    round_runs, round_vols = start.get_round_clubs_runs_and_vols()
    answer = ''
    answer += (
        'Всего участников: ' + str(start.get_participants_number()) +
        ' (из них неизвестных: ' + str(start.get_unknown_participants_number()) + ')\n'
    )
    answer += (
        'Всего бегунов: ' + str(start.get_runners_number()) +
        ' (из них неизвестных: ' + str(start.get_unknown_runners_number()) + ')\n'
    )
    answer += (
        'Всего волонтёров: ' + str(start.get_volunteers_number()) +
        ' (из них неизвестных: ' + str(start.get_unknown_volunteers_number()) + ')\n'
    )
    answer += 'Всего неизвестных: ' + str(start.get_unknown_participants_number()) + '\n' + '\n'
    answer += start.get_team_text() + '\n' + '\n'
    answer += 'Беговые клубы на сегодняшнем старте: \n' + print_run_clubs(start.get_clubs_set())
    answer += 'Юбилейные волонтёрства: \n' + print_round_clubs(round_vols) + '\n' + '\n'
    answer += 'Юбилейные финиши: \n' + print_round_clubs(round_runs) + '\n' + '\n'
    rewards = start.get_rewards()
    answer += 'Награды: \n' + print_reward_to_names(rewards) + '\n' + '\n'
    return answer


@bot.message_handler(func=lambda message: True)
def general_message_handler(message):
    if message is None:
        return

    text = getattr(message, 'text', None)
    if not isinstance(text, str) or not text.strip():
        _send_text(message, 'Отправьте ссылку на результаты старта 5 вёрст.')
        return

    _send_text(message, 'Запрос получен. Выполняю!')

    link = text.strip()
    if not is_valid_result_url(link):
        _send_text(message, 'Неправильная ссылка! Проверьте ссылку и попробуйте ещё раз')
        return

    try:
        PS = ProcessorOfStart(link)
        start = PS.process_start()
        answer = build_report(start)
    except PageNotFound:
        _send_text(message, 'Страница не найдена. Проверьте ссылку и попробуйте ещё раз')
        return
    except ResultsNotLoaded:
        _send_text(message, 'Результаты этого старта ещё не загружены. Попробуйте позже')
        return
    except requests.RequestException as e:
        print(f"Ошибка загрузки страницы: {e}")
        _send_text(message, 'Не удалось загрузить страницу. Попробуйте ещё раз позже')
        return
    except Exception as e:
        print(f"Ошибка обработки старта: {e}")
        _send_text(message, 'Не удалось обработать страницу. Попробуйте ещё раз позже')
        return

    _send_long_text(message, answer)


@app.route('/' + TOKEN, methods=['POST'])
def get_message():
    if not request.is_json:
        return 'invalid content', 400

    try:
        json_data = request.get_json()
        update = telebot.types.Update.de_json(json_data)
        if not update:
            print("Пустое сообщение")
            return 'ok', 200

        message = getattr(update, 'message', None)
        if message is None:
            print("Пустое сообщение")
            return 'ok', 200

        general_message_handler(message)
        return 'ok', 200

    except Exception as e:
        print(f"Critical error1: {str(e)}")
        return 'server error', 200


@app.route('/setwebhook')
def set_webhook():
    url = f'{RENDER_URL.rstrip("/")}/{TOKEN}'
    bot.remove_webhook()
    bot.set_webhook(url=url)
    return 'ok', 200


@app.route('/')
def health_check():
    return jsonify({
        'status': 'active',
        'token_loaded': bool(TOKEN),
        'server': 'Render'
    }), 200


if __name__ == '__main__':
    # Проверка наличия токена при запуске
    if not TOKEN:
        print("ОШИБКА: Токен бота не загружен")
        exit(1)

    app.run(host='0.0.0.0', port=10000)

import json
import os
import random
import re
import subprocess
import sys
import webbrowser

import cv2
import numpy as np
import pyaudio
import pyttsx3
import requests
import vosk
from PIL import Image, ImageDraw, ImageFont

RATE = 16000
CHUNK = 8000

_characters_cache = None
_mic_stream = None


def speak(text):
    print(f"Ассистент: {text}")
    if _mic_stream:
        _mic_stream.stop_stream()
    # pyttsx3 на macOS ломается после нескольких вызовов — переинициализируем каждый раз
    engine = pyttsx3.init()
    engine.setProperty('rate', 150)
    engine.say(text)
    engine.runAndWait()
    del engine
    if _mic_stream:
        _mic_stream.start_stream()


# ─────────────────── Jikan API ───────────────────

def get_characters():
    global _characters_cache
    if _characters_cache is not None:
        return _characters_cache
    try:
        resp = requests.get(
            "https://api.jikan.moe/v4/anime/22319/characters",
            timeout=10
        )
        resp.raise_for_status()
        _characters_cache = resp.json().get("data", [])
        return _characters_cache
    except requests.exceptions.RequestException:
        return []


def find_kaneki(characters):
    for char in characters:
        if "kaneki" in char.get("character", {}).get("name", "").lower():
            return char
    return None


def download_image(url):
    try:
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        arr = np.frombuffer(resp.content, dtype=np.uint8)
        return cv2.imdecode(arr, cv2.IMREAD_COLOR)
    except Exception:
        return None


def draw_cyrillic(img, text, position, font_size=36, color_bgr=(255, 255, 255)):
    """cv2.putText не поддерживает кириллицу — рисуем через PIL, конвертируем обратно"""
    img_pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(img_pil)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", font_size)
    except Exception:
        font = ImageFont.load_default()
    color_rgb = tuple(reversed(color_bgr))
    draw.text(position, text, font=font, fill=color_rgb)
    return cv2.cvtColor(np.array(img_pil), cv2.COLOR_RGB2BGR)


def show_character_image(char_data, user_name):
    char_name = char_data.get("character", {}).get("name", "???")
    images = char_data.get("character", {}).get("images", {})
    img_url = (images.get("jpg", {}).get("image_url") or
               images.get("webp", {}).get("image_url"))

    if not img_url:
        speak("Фото персонажа не найдено.")
        return

    img = download_image(img_url)
    if img is None:
        speak("Не удалось загрузить фото.")
        return

    # Имя пользователя сверху, имя персонажа снизу
    img = draw_cyrillic(img, user_name.capitalize(), (10, 10),
                        font_size=36, color_bgr=(255, 255, 255))
    img = draw_cyrillic(img, char_name, (10, img.shape[0] - 45),
                        font_size=28, color_bgr=(100, 255, 0))

    # cv2.imshow на macOS не дружит с event loop — сохраняем файл и открываем Preview
    tmp_path = os.path.join(os.path.dirname(__file__), "_character_tmp.jpg")
    cv2.imwrite(tmp_path, img)
    subprocess.Popen(["open", tmp_path])


# ─────────────────── команды ───────────────────

def cmd_anime():
    speak("Открываю Токийский Гуль!")
    webbrowser.open("https://www.anilibria.tv/release/tokyo-ghoul.html")


def cmd_opening():
    video = os.path.join(os.path.dirname(__file__), "opening.mp4")
    if not os.path.exists(video):
        speak("Файл opening.mp4 не найден рядом со скриптом.")
        return
    speak("Включаю опенинг!")
    subprocess.Popen(["open", video])


def cmd_character(text):
    match = re.search(r'зовут\s+(\w+)', text)
    if not match:
        speak("Не расслышал имя. Скажи: меня зовут имя, какой я персонаж.")
        return

    user_name = match.group(1).lower()
    speak(f"Ищу твоего персонажа, {user_name}...")

    characters = get_characters()
    if not characters:
        speak("Не удалось загрузить персонажей. Проверь интернет.")
        return

    if user_name == "альберт":
        char = find_kaneki(characters) or random.choice(characters)
    else:
        char = random.choice(characters)

    char_name = char.get("character", {}).get("name", "Неизвестный")
    speak(f"Ты — {char_name}!")
    show_character_image(char, user_name)


# ─────────────────── диспетчер ───────────────────

def process_command(text):
    text = text.lower()
    print(f"[распознано]: {text}")

    if "привет" in text:
        speak("Охаё, семпай!")
    elif "давай посмотрим" in text or "любимое аниме" in text or "токийский гуль" in text:
        cmd_anime()
    elif "опенинг" in text or "оппонент" in text:
        cmd_opening()
    elif "зовут" in text and ("персонаж" in text or "герой" in text):
        cmd_character(text)
    elif any(w in text for w in ["выход", "стоп", "выйти", "пока"]):
        speak("Пока!")
        return False
    else:
        speak("Не понял команду.")

    return True


# ─────────────────── main ───────────────────

def main():
    model_path = os.path.join(os.path.dirname(__file__), "model")
    if not os.path.exists(model_path):
        print(f"Модель Vosk не найдена: {model_path}")
        sys.exit(1)

    model = vosk.Model(model_path)
    recognizer = vosk.KaldiRecognizer(model, RATE)

    global _mic_stream
    p = pyaudio.PyAudio()
    _mic_stream = p.open(format=pyaudio.paInt16, channels=1, rate=RATE,
                         input=True, frames_per_buffer=CHUNK)
    _mic_stream.start_stream()

    speak("Слушаю")

    running = True
    try:
        while running:
            data = _mic_stream.read(CHUNK, exception_on_overflow=False)
            if recognizer.AcceptWaveform(data):
                result = json.loads(recognizer.Result())
                text = result.get("text", "").strip()
                if text:
                    running = process_command(text)
    finally:
        _mic_stream.stop_stream()
        _mic_stream.close()
        p.terminate()


if __name__ == "__main__":
    main()

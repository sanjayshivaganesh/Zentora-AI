import os
import pytesseract
import cv2
import numpy as np
import pyautogui
import requests
import json
import time
import keyboard
from PIL import ImageGrab

# =====================
# CONFIG
# =====================
with open("config.json", "r") as f:
    CONFIG = json.load(f)

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
MODEL = CONFIG.get("MODEL", "grok-4")  # fallback if not set
if not OPENROUTER_API_KEY:
    print("[ERROR] OPENROUTER_API_KEY is not set. Export it before using LLM cleanup (see .env.example).")

# =====================
# OCR CAPTURE
# =====================
def capture_active_window_ocr():
    """Fallback OCR capture of the active screen region."""
    try:
        x, y, w, h = pyautogui.getActiveWindow().box
        screenshot = ImageGrab.grab(bbox=(x, y, x + w, y + h))
    except Exception:
        # fallback: capture full screen if UIA fails
        screenshot = ImageGrab.grab()

    img = cv2.cvtColor(np.array(screenshot), cv2.COLOR_RGB2BGR)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    # preprocess for better OCR
    gray = cv2.threshold(gray, 150, 255, cv2.THRESH_BINARY)[1]
    text = pytesseract.image_to_string(gray)

    return text.strip()

# =====================
# LLM CALL
# =====================
def query_llm(prompt):
    if not OPENROUTER_API_KEY:
        print("[ERROR] OPENROUTER_API_KEY is not set. Export it before using LLM cleanup (see .env.example).")
        return None

    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json"
    }
    try:
        data = {
            "model": MODEL,
            "messages": [
                {"role": "system", "content": "You are a text-cleaning assistant. Remove irrelevant UI text, menu items, and weird characters. Keep only the main readable body text for the user."},
                {"role": "user", "content": prompt}
            ]
        }

        response = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers=headers,
            data=json.dumps(data)
        )

        if response.status_code != 200:
            print(f"[LLM Error] {response.status_code} - {response.text}")
            return None

        result = response.json()
        return result["choices"][0]["message"]["content"]

    except Exception as e:
        print(f"❌ Exception in query_llm: {e}")
        return None

# =====================
# MAIN LOOP
# =====================
def main():
    print("[INFO] Press CTRL+SHIFT+S to capture OCR + clean text")
    print("[INFO] Press ESC to quit.")

    while True:
        if keyboard.is_pressed("ctrl+shift+s"):
            print("\n[INFO] Hotkey pressed, capturing...")
            ocr_text = capture_active_window_ocr()

            if not ocr_text:
                print("[OCR] No text detected.")
                time.sleep(1)
                continue

            print("\n===== RAW OCR OUTPUT =====")
            print(ocr_text)

            cleaned_text = query_llm(ocr_text)
            if cleaned_text:
                print("\n===== CLEANED TEXT =====")
                print(cleaned_text)

                # Ask user what they want next
                user_prompt = input("\nWhat do you want to do with this text? > ")
                if user_prompt.strip():
                    followup = query_llm(f"User request: {user_prompt}\n\nContext text:\n{cleaned_text}")
                    print("\n===== LLM FOLLOWUP =====")
                    print(followup if followup else "[LLM followup failed]")

            time.sleep(1)

        elif keyboard.is_pressed("esc"):
            print("[INFO] Exiting.")
            break

        time.sleep(0.1)


if __name__ == "__main__":
    main()


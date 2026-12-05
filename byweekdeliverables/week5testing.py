import os
import hashlib
import pdfplumber
import pytesseract
from PIL import ImageGrab
import pygetwindow as gw
import keyboard
import pyttsx3
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
import requests

# =============== CONFIG ===============
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
PDF_FOLDER = "C:/Users/SanjayShivaganesh/Documents/PDFs"
if not OPENROUTER_API_KEY:
    print("[ERROR] OPENROUTER_API_KEY is not set. Export it before requesting a summary (see .env.example).")

# Initialize TTS
engine = pyttsx3.init()
cache = {}

# =============== HELPERS ===============

def speak(text):
    engine.say(text)
    engine.runAndWait()

def hash_text(text):
    return hashlib.md5(text.encode()).hexdigest()

# -------- PDF Extraction --------
def extract_from_pdf(pdf_path):
    try:
        with pdfplumber.open(pdf_path) as pdf:
            text = ""
            for page in pdf.pages:
                text += page.extract_text() or ""
        return text.strip(), "PDF"
    except Exception as e:
        return "", f"PDF error: {e}"

# -------- Browser Extraction --------
def extract_from_browser():
    try:
        options = Options()
        options.add_argument("--headless")
        driver = webdriver.Chrome(options=options)

        active_window = gw.getActiveWindow()
        url = active_window.title if active_window else "https://example.com"

        driver.get(url)
        text = driver.find_element("tag name", "body").text
        driver.quit()
        return text.strip(), "Webpage"
    except Exception as e:
        return "", f"Web error: {e}"

# -------- OCR Extraction --------
def extract_with_ocr():
    try:
        screenshot = ImageGrab.grab()
        text = pytesseract.image_to_string(screenshot)
        return text.strip(), "OCR"
    except Exception as e:
        return "", f"OCR error: {e}"

# -------- LLM via OpenRouter --------
def summarize_text(text, source_type="generic"):
    key = hash_text(text + source_type)
    if key in cache:
        return cache[key]

    if not OPENROUTER_API_KEY:
        message = "OPENROUTER_API_KEY is not set. Export it before requesting a summary (see .env.example)."
        print(f"[ERROR] {message}")
        return message

    prompt = f"You are helping a blind user. The text came from: {source_type}. Clean it up and summarize clearly and concisely:\n\n{text}"

    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "HTTP-Referer": "http://localhost",  # change if you have a real site
        "X-Title": "Accessibility Reader"
    }

    data = {
        "model": "xai/grok-beta",
        "messages": [
            {"role": "user", "content": prompt}
        ],
        "max_tokens": 400
    }

    response = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers=headers,
        json=data
    )

    if response.status_code != 200:
        return f"Error from LLM: {response.text}"

    summary = response.json()["choices"][0]["message"]["content"]
    cache[key] = summary
    return summary

# -------- Master Flow --------
def capture_and_summarize():
    print("Hotkey pressed! Capturing active window...")

    text, method = extract_from_pdf(os.path.join(PDF_FOLDER, "sample.pdf"))
    if not text:
        text, method = extract_from_browser()
    if not text:
        text, method = extract_with_ocr()

    if not text:
        speak("Sorry, I could not extract any text.")
        return

    print(f"[{method}] Extracted text:\n{text[:200]}...\n")
    speak(text[:200])
    summarize = input("Would you like a summary? (y/n): ").strip().lower()
    if summarize == 'y':
        summary = summarize_text(text, method)
        print(f"Summary:\n{summary}\n")
        speak(summary)
    else:
        print("No summary requested.")
# =============== HOTKEY ===============
keyboard.add_hotkey("ctrl+shift+s", capture_and_summarize)

print("Hotkey listener started. Press Ctrl+Shift+S to capture text and summarize.")
keyboard.wait("esc")
print("exiting...")
speak("Exiting. Goodbye!")


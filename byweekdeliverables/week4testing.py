import os
import re
import pygetwindow as gw
import pyautogui
import pytesseract
from PIL import Image
import pywinauto
from pywinauto import Desktop
import pyttsx3
import keyboard
import pdfplumber

PDF_FOLDER = r"C:\Users\Sanjay Shivaganesh\Downloads\PDFs"  # User sets this once

# setup speaking engine
tts_engine = pyttsx3.init()
def speak(text):
    tts_engine.say(text)
    tts_engine.runAndWait()

# pdf extraction
def extract_pdf_text_from_window(window_title):
    # Look for PDFs in the folder matching window title
    for filename in os.listdir(PDF_FOLDER):
        if filename.lower().endswith(".pdf") and filename.lower() in window_title.lower():
            pdf_path = os.path.join(PDF_FOLDER, filename)
            try:
                with pdfplumber.open(pdf_path) as pdf:
                    pages = [page.extract_text() for page in pdf.pages]
                    text = "\n".join(filter(None, pages))
                    if text.strip():
                        return text, filename
            except:
                return None, None
    return None, None

# browser reading
def extract_browser_text(window):
    try:
        # Screenshot active window
        bbox = (window.left, window.top, window.right, window.bottom)
        screenshot = pyautogui.screenshot(region=bbox)

        # Top 10% of image for URL bar
        url_height = int((window.bottom - window.top) * 0.1)
        url_image = screenshot.crop((0, 0, window.right - window.left, url_height))
        url_text = pytesseract.image_to_string(url_image).strip()

        # Rest of window for page text
        content_image = screenshot.crop((0, url_height, window.right - window.left, window.bottom - window.top))
        content_text = pytesseract.image_to_string(content_image).strip()

        return content_text, url_text
    except:
        return None, None

# direct extraction of text
def extract_direct_text(window_title):
    try:
        app = Desktop(backend="uia").window(title=window_title)
        text = app.window_text()
        if text.strip():
            return text
    except:
        return None
    return None

# UIA fallback
def extract_uia_text(window_title):
    try:
        app = Desktop(backend="uia").window(title=window_title)
        texts = []
        for child in app.descendants():
            try:
                txt = child.window_text()
                if txt.strip():
                    texts.append(txt)
            except:
                continue
        if texts:
            return "\n".join(texts)
    except:
        return None
    return None

# --- OCR fallback ---
def extract_ocr_text(window):
    try:
        bbox = (window.left, window.top, window.right, window.bottom)
        screenshot = pyautogui.screenshot(region=bbox)
        gray = screenshot.convert("L")
        text = pytesseract.image_to_string(gray)
        if text.strip():
            return text
    except:
        return None
    return None

# --- Main capture function ---
def capture_text():
    active_window = gw.getActiveWindow()
    if not active_window:
        print("No active window detected.")
        speak("No active window detected.")
        return None, None

    window_title = active_window.title
    window_class = active_window._hWnd  # optional for more advanced detection

    # 1️⃣ Check if PDF
    text, filename = extract_pdf_text_from_window(window_title)
    if text:
        method = "PDF Extraction"
        print(f"Captured from PDF: {filename}")
        speak(f"Text successfully captured from PDF {filename}")
        return text, method

    # 2️⃣ Check if Browser
    if "chrome" in window_title.lower() or "edge" in window_title.lower() or "firefox" in window_title.lower():
        content_text, url_text = extract_browser_text(active_window)
        if content_text:
            method = "Browser OCR"
            print(f"Captured from browser URL: {url_text}")
            speak(f"Text successfully captured from browser, URL: {url_text}")
            return content_text, method

    # 3️⃣ Direct extraction
    text = extract_direct_text(window_title)
    method = "Direct Text Extraction"

    # 4️⃣ UIA fallback
    if not text:
        text = extract_uia_text(window_title)
        method = "UI Automation (UIA)"

    # 5️⃣ OCR fallback
    if not text:
        text = extract_ocr_text(active_window)
        method = "OCR"

    # Feedback
    if text:
        print(f"Text captured via {method}:\n{text[:200]}...")
        speak(f"Text successfully captured via {method}")
    else:
        print("No text could be captured from the current window.")
        speak("No text could be captured from the current window.")

    return text, method

# --- Global Hotkey ---
def main():
    hotkey = "ctrl+alt+c"
    print(f"Press {hotkey} to capture text from the active window.")
    speak(f"Press {hotkey} to capture text from the active window.")
    keyboard.add_hotkey(hotkey, capture_text)
    print("Listening for hotkey...")
    keyboard.wait()

if __name__ == "__main__":
    main()


    





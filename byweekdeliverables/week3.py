#screenshot + OCR + preprocessing + console output
import pygetwindow as gw
import pyautogui
from PIL import Image, ImageFilter, ImageOps
import pytesseract
import keyboard
import time
import os
import pyttsx3
engine = pyttsx3.init()
engine.setProperty("rate", 180)   # speaking speed (words per minute)
engine.setProperty("volume", 1.0) # 0.0 to 1.0

# -----------------------------
# CONFIG
HOTKEY_CAPTURE = "ctrl+shift+r"  # change if you want
SCREENSHOT_SAVE_PATH = "screenshot.png"
pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"  # Windows Tesseract path

# -----------------------------
# FUNCTIONS
def capture_active_window():
    """Capture screenshot of currently active window"""
    window = gw.getActiveWindow()
    if window is None:
        print("[ERROR] No active window detected.")
        return None
    
    x, y, w, h = window.left, window.top, window.width, window.height
    screenshot = pyautogui.screenshot(region=(x, y, w, h))
    screenshot.save(SCREENSHOT_SAVE_PATH)
    print(f"[INFO] Screenshot saved: {SCREENSHOT_SAVE_PATH}")
    return SCREENSHOT_SAVE_PATH

def preprocess_image(image_path):
    """Preprocess image for OCR"""
    img = Image.open(image_path)
    img = img.convert("L")  # grayscale
    img = img.filter(ImageFilter.MedianFilter())
    img = ImageOps.invert(img)  # sometimes helps with dark backgrounds
    # Optional: resize if too small
    width, height = img.size
    if width < 800:
        img = img.resize((width*2, height*2))
    return img

def ocr_image(image):
    """Run Tesseract OCR on preprocessed image"""
    try:
        text = pytesseract.image_to_string(image, lang="eng", config="--psm 6")
        if text.strip() == "":
            print("[WARN] OCR returned empty text.")
        return text
    except Exception as e:
        print("[ERROR] OCR failed:", e)
        return ""

def say_text(text):
    """Convert text to speech (optional)"""
    if not text.strip():
        return
    engine.say(text)
    engine.runAndWait()

def run_pipeline():
    path = capture_active_window()
    if path is None:
        return
    img = preprocess_image(path)
    text = ocr_image(img)
    print("\n[OCR OUTPUT START]\n")
    print(text)
    print("\n[OCR OUTPUT END]\n")
    say_text(text)

print(f"Press {HOTKEY_CAPTURE} to capture & OCR active window. Press 'q' to quit.")

while True:
    if keyboard.is_pressed(HOTKEY_CAPTURE):
        print("[INFO] Hotkey pressed, capturing...")
        run_pipeline()
        time.sleep(1)  

    if keyboard.is_pressed("q"):
        print("[INFO] Quitting...")
        break

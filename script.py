import os
import time
import json
import pyttsx3
import pytesseract
import pdfplumber
import requests
from pynput import keyboard
from PIL import Image, ImageGrab
import threading
import queue
import speech_recognition as sr
import re, hashlib
import pygetwindow as gw
import pyautogui
from PIL import ImageEnhance, ImageFilter
from transformers import pipeline
# ---------------------------
# CONFIG
# ---------------------------
SETTINGS_FILE = "settings.json"
OCR_ENABLED = True
SUMMARY_MODE = True
TTS_SPEED = 150
TTS_VOLUME = 0.8
CACHE_DIR = "cache"
os.makedirs(CACHE_DIR, exist_ok=True)
MATH_SYMBOLS = [
    r'=', r'\+', r'-', r'×', r'\\times', r'\\cdot', r'/', r'\^', r'_', r'\\sqrt', r'\\frac',
    r'\(', r'\)', r'\[', r'\]', r'\{', r'\}', r'∫', r'∑', r'π', r'lim', r'sin', r'cos', r'tan',
    r'\\alpha', r'\\beta', r'\\gamma'
]
MATH_REGEX = re.compile("|".join(MATH_SYMBOLS), re.IGNORECASE)
# settings structure
default_settings = {
    "hotkeys": {
        "next": "n",
        "previous": "p",
        "toggle_summary": "s",
        "pause": " ",
        "follow_up": "q",
        "settings_menu": "m",
        "scan-math": "x",
        "read-screen": "r"
    },
    "voice_rate": 150,
    "voice_volume": 0.8,
    "default_output": "summary",
    "cache_enabled": True,
    "edge_driver_path": "C:/path/to/msedgedriver.exe",
    "mathpix_enabled": False,
    "math_detection_threshold": 1
}
def load_settings():
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            # merge defaults for missing keys
            merged = default_settings.copy()
            for k, v in data.items():
                if isinstance(v, dict) and k in merged:
                    merged[k].update(v)
                else:
                    merged[k] = v
            return merged
        except Exception as e:
            print(f"[WARN] Failed to load settings, using defaults: {e}")
    return default_settings.copy()
def save_settings(settings):
    try:
        to_save = dict(settings)
        # Never write the API key back to the tracked settings file.
        if "openrouter_api_key" in to_save:
            to_save["openrouter_api_key"] = ""
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(to_save, f, indent=2)
    except Exception as e:
        print(f"[ERROR] Could not save settings: {e}")
settings = load_settings()
EDGE_DRIVER_PATH = os.environ.get("EDGE_DRIVER_PATH") or settings.get("edge_driver_path", "C:/This PC/Downloads/edgedriver_win64/msedgedriver.exe")
TESSERACT_PATH = os.environ.get("TESSERACT_CMD") or settings.get("tesseract_cmd", r"C:\Program Files\Tesseract-OCR\tesseract.exe")
API_KEY = os.getenv("OPENROUTER_API_KEY") or settings.get("openrouter_api_key", "")
TTS_SPEED = settings.get("voice_rate", TTS_SPEED)
TTS_VOLUME = settings.get("voice_volume", TTS_VOLUME)
# small lock for thread-safe reader updates
reader_lock = threading.Lock()
current_reader = None
def settings_menu(reader=None): 
    """
    Interactive settings menu for TTS and user preferences.
    Updates are saved to settings.json and global variables.
    """
    global TTS_SPEED, TTS_VOLUME, settings
    settings = load_settings()  # reload from disk in case of external changes
    speak("Opening settings menu.")
    while True:
        print("\n--- SETTINGS ---")
        print(f"1. Voice rate (current: {settings['voice_rate']})")
        print(f"2. Voice volume (current: {int(settings['voice_volume']*100)}%)")
        print(f"3. Default output (summary/raw) (current: {settings['default_output']})")
        print(f"4. Cache enabled (current: {settings['cache_enabled']})")
        print(f"5. Hotkey remap (current: {settings['hotkeys']})")
        print(f"6. EdgeDriver path (current: {settings['edge_driver_path']})")
        print("0. Exit settings")
        
        choice = input("Choose option to modify: ").strip()
        
        if choice == "1":
            new_rate = input("Enter new voice rate: ").strip()
            if new_rate.isdigit():
                settings["voice_rate"] = int(new_rate)
                TTS_SPEED = settings["voice_rate"]
                engine.setProperty("rate", TTS_SPEED)
                speak(f"Voice rate set to {settings['voice_rate']}")
        
        elif choice == "2":
            new_vol = input("Enter new voice volume (0-100): ").strip()
            if new_vol.isdigit():
                settings["voice_volume"] = max(0, min(int(new_vol)/100, 1.0))
                TTS_VOLUME = settings["voice_volume"]
                engine.setProperty("volume", TTS_VOLUME)
                speak(f"Volume set to {int(settings['voice_volume']*100)} percent")
        
        elif choice == "3":
            new_out = input("Enter default output (summary/raw): ").strip().lower()
            if new_out in ["summary", "raw"]:
                settings["default_output"] = new_out
                if reader:
                    reader.SUMMARY_MODE = (new_out == "summary")
                    reader.chunks = chunk_text(
                            reader.summary_text if reader.SUMMARY_MODE else reader.raw_text
                        )
                    reader.current_idx = 0
                speak(f"Default output set to {new_out}")
        
        elif choice == "4":
            toggle = input("Enable cache? (yes/no): ").strip().lower()
            settings["cache_enabled"] = toggle in ["yes", "y"]
            speak(f"Caching {'enabled' if settings['cache_enabled'] else 'disabled'}")
        
        elif choice == "5":
            print("Current hotkeys:", settings["hotkeys"])
            for action in settings["hotkeys"]:
                new_key = input(f"Press new key for {action} (leave blank to keep current): ").strip()
                if new_key:
                    settings["hotkeys"][action] = new_key
            speak("Hotkeys updated")
        
        elif choice == "6":
            new_path = input("Enter new EdgeDriver path: ").strip()
            if new_path:
                settings["edge_driver_path"] = new_path
                speak("EdgeDriver path updated.")
        
        elif choice == "0":
            speak("Exiting settings.")
            break
        
        else:
            speak("Invalid choice.")
        
        # Save settings after every change
        save_settings(settings)
# ---------------------------
# TTS ENGINE WITH QUEUE
# ---------------------------
# after engine = pyttsx3.init()
engine_lock = threading.Lock()  # ensure engine operations are thread-safe
engine = pyttsx3.init()
engine.setProperty('rate', TTS_SPEED)
engine.setProperty('volume', TTS_VOLUME)

speech_queue = queue.Queue()
paused = threading.Event()
paused.set()  # initially not paused

def tts_worker():
    while True:
        text = speech_queue.get()
        if text is None:  # shutdown signal
            break
        print(f"[DEBUG] tts_worker: speaking {len(text)} chars")
        paused.wait()  # block if paused
        try:
            engine.say(text)
            engine.runAndWait()
        except Exception as e:
            print("[ERROR] tts_worker engine error:", e)
        speech_queue.task_done()

threading.Thread(target=tts_worker, daemon=True).start()

def speak(text):
    speech_queue.put(text)

def validate_tools():
    missing = []
    if not os.path.exists(TESSERACT_PATH):
        missing.append(("Tesseract", TESSERACT_PATH))
    if not os.path.exists(EDGE_DRIVER_PATH):
        missing.append(("EdgeDriver", EDGE_DRIVER_PATH))
    for name, path in missing:
        print(f"[ERROR] {name} not found at: {path}")
        speak(f"{name} not found. Please update your settings.")

validate_tools()

def toggle_pause_tts(reader=None):
    if paused.is_set():
        paused.clear()
        with engine_lock:
            try:
                engine.stop()
            except Exception:
                pass
        speak("Paused reading.")
    else:
        paused.set()
        speak("Resuming reading.")
        if reader:
            reader.read_current()  # resume reading current chunk


# ---------------------------
# CACHE SYSTEM
# ---------------------------
def hash_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def cache_path(key):
    return os.path.join(CACHE_DIR, f"{key}.json")

def save_to_cache(key, raw_text, summary):
    data = {"raw_text": raw_text, "summary": summary}
    with open(cache_path(key), "w", encoding="utf-8") as f:
        json.dump(data, f)

def load_from_cache(key):
    path = cache_path(key)
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)  # always dict
    return None

# ---------------------------
# TEXT EXTRACTION
# ---------------------------
def extract_pdf_text(file_path):
    try:
        with pdfplumber.open(file_path) as pdf:
            text = ""
            for page in pdf.pages:
                page_text = page.extract_text()
                if page_text:
                    text += page_text + "\n"
        return text.strip()
    except:
        return None

def is_scanned_pdf(file_path, min_chars_per_page=30, sample_pages=3):
    """
    Heuristically check if a PDF is scanned (image-based).
    Returns True if most sampled pages contain little/no extractable text.
    """
    try:
        with pdfplumber.open(file_path) as pdf:
            total_pages = len(pdf.pages)
            if total_pages == 0:
                return True

            # Sample first N pages (or all if shorter)
            check_pages = min(sample_pages, total_pages)
            text_counts = []

            for i in range(check_pages):
                page = pdf.pages[i]
                text = page.extract_text() or ""
                text_counts.append(len(text.strip()))

            # If most sampled pages have almost no text → scanned
            blankish = sum(1 for c in text_counts if c < min_chars_per_page)
            return blankish >= (check_pages // 2 + 1)

    except Exception as e:
        print(f"[WARN] Could not check PDF type: {e}")
        return True

def ocr_pdf(file_path):
    """
    Perform OCR on a PDF, page by page, with basic pre-processing
    and progress updates.
    """
    text = []
    with pdfplumber.open(file_path) as pdf:
        total_pages = len(pdf.pages)
        for i, page in enumerate(pdf.pages):
            try:
                img = page.to_image(resolution=300).original.convert("L")  # grayscale
                # Optional: apply thresholding to improve OCR
                # img = img.point(lambda x: 0 if x < 140 else 255)
                page_text = pytesseract.image_to_string(img)
                if page_text.strip():
                    text.append(page_text.strip())
            except Exception as e:
                speak(f"OCR failed on page {i+1}: {e}")
            speak(f"OCR progress: Page {i+1} of {total_pages}")
    return "\n\n".join(text)

def ocr_image(file_path):
    img = Image.open(file_path)
    text = pytesseract.image_to_string(img)
    return text.strip()

# ---------------------------
# SUMMARIZATION (stub - replace with LLM API)
# ---------------------------

def summarize_text(text, source_type="generic"):
    """
    Summarize text using OpenRouter LLM if available.
    Falls back to a lightweight local summarizer on any error (including 401/402).
    """

    key = hash_text(text)
    cached = load_from_cache(key)
    if cached:
        print("[DEBUG] summarize_text: loaded from cache")
        return cached["summary"]

    if not API_KEY:
        print("[WARN] OPENROUTER_API_KEY is not set. Using local summarizer fallback.")
        summary = local_model_summarize(text)
        save_to_cache(key, text, summary)
        return summary

    print("[DEBUG] summarize_text: calling LLM (source_type=%s, len=%d)" % (source_type, len(text)))
    prompt = (
        f"You are helping a blind user. The text came from: {source_type}. "
        f"Clean it up and summarize clearly and concisely:\n\n{text}"
    )

    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "HTTP-Referer": "http://localhost",
        "X-Title": "Accessibility Reader",
        "Content-type": "application/json"
    }

    data = {
        "model": "deepseek/deepseek-chat-v3-0324:free",
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 500
    }

    try:
        response = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers=headers,
            json=data,
            timeout=20
        )
        response.raise_for_status()
        # ensure expected JSON structure
        j = response.json()
        summary = j.get("choices", [{}])[0].get("message", {}).get("content")
        if not summary:
            raise ValueError("LLM returned unexpected response structure")
        print("[DEBUG] summarize_text: LLM returned, len=%d" % len(summary))
    except requests.exceptions.HTTPError as he:
        status = he.response.status_code if he.response is not None else None
        print(f"[ERROR] summarize_text: HTTP error {status}: {he}")
        if status == 401:
            speak("Summary service returned unauthorized. Using local fallback summary.")
        elif status == 402:
            speak("Summary service requires payment or credits. Using local fallback summary.")
        else:
            speak("Summary service is unavailable. Using local fallback summary.")
        summary = local_model_summarize(text)
    except Exception as e:
        print(f"[ERROR] summarize_text: LLM call failed: {e}")
        speak("Failed to contact summary service. Using local fallback summary.")
        summary = local_model_summarize(text)

    save_to_cache(key, text, summary)
    return summary

def clean_text_with_local_model(raw_text):
    """
    Heuristic cleaning for OCR/browser-capture noise:
      - normalize whitespace
      - remove URLs/emails
      - drop lines that are likely UI/Chrome (very short or mostly punctuation)
      - remove repeated separators and inline artifacts
    Returns cleaned_text (still suitable for summarization).
    """
    if not raw_text:
        return ""

    # normalize line endings and collapse runs of whitespace
    txt = raw_text.replace('\r\n', '\n').replace('\r', '\n')
    txt = re.sub(r'\t', ' ', txt)
    txt = re.sub(r' {2,}', ' ', txt)

    lines = [l.strip() for l in txt.splitlines()]

    cleaned_lines = []
    for l in lines:
        if not l:
            continue

        # Remove obvious chrome/window/tab titles like "Document - Google Chrome" or single words like "New Tab"
        # Drop very short single-word lines or lines with mostly non-alphanumeric characters
        alpha_num = len(re.findall(r'[A-Za-z0-9]', l))
        total = max(1, len(l))
        non_alnum_ratio = 1 - (alpha_num / total)
        if len(l) < 4 and ' ' not in l:
            # single short token (likely UI)
            continue
        if non_alnum_ratio > 0.6:
            # mostly punctuation → skip
            continue

        # Remove URLs and emails inline
        l = re.sub(r'https?://\S+|www\.\S+|\S+@\S+\.\S+', '', l)

        # Remove long sequences of repeated punctuation (---- ==== ****)
        l = re.sub(r'[\-=_\*]{3,}', ' ', l)

        # Remove odd unicode control characters
        l = re.sub(r'[\u2000-\u206F\u2E00-\u2E7F]+', '', l)

        # Trim leftover leading/trailing punctuation
        l = l.strip(" \t\n-–—:;,.•·")

        if len(l) < 3:
            continue

        # Drop lines that look like navigation breadcrumbs (many short tokens like "Home > Docs > Something")
        if l.count('>') >= 2 or re.match(r'^[\w\s]{0,40}\s+[-–—]\s+[\w\s]{0,40}$', l):
            continue

        cleaned_lines.append(l)

    cleaned_text = '\n'.join(cleaned_lines).strip()

    # Final collapse: remove repeated blank lines
    cleaned_text = re.sub(r'\n{2,}', '\n\n', cleaned_text)

    # Optional: if you configured a local model for stylistic cleanup, call it here with small inputs only
    if settings.get("local_model"):
        # DON'T send entire huge docs into the optional stylistic local model; only a short snippet
        snippet = cleaned_text[:4000]
        try:
            cleaned_snip = local_model_summarize(snippet)
            # if the local model returns something sensible, stitch it back (replace leading portion)
            if cleaned_snip and len(cleaned_snip) > 50:
                cleaned_text = cleaned_snip + ("\n\n" + cleaned_text[4000:] if len(cleaned_text) > 4000 else "")
        except Exception as e:
            print("[WARN] stylistic local model failed:", e)

    return cleaned_text


# initialize summarizer lazily to avoid slow import on startup
_local_summarizer = None
def _get_local_summarizer():
    global _local_summarizer
    if _local_summarizer is None:
        try:
            # pick a lightweight model; change if you have GPU and want larger models
            _local_summarizer = pipeline("summarization", model="sshleifer/distilbart-cnn-12-6")
        except Exception as e:
            print("[ERROR] Failed to initialize local summarizer:", e)
            _local_summarizer = None
    return _local_summarizer

def _chunk_for_local_model(text, max_chars=1200):
    """Simple character-based chunker that tries to split on sentence boundaries."""
    if not text:
        return []
    sentences = re.split(r'(?<=[.!?])\s+', text)
    chunks, cur = [], ""
    for s in sentences:
        if len(cur) + len(s) + 1 <= max_chars:
            cur = (cur + " " + s).strip()
        else:
            if cur:
                chunks.append(cur)
            cur = s
    if cur:
        chunks.append(cur)
    return chunks

def local_model_summarize(text):
    """
    Chunk-aware local summarizer.
    Returns a short concatenated summary.
    """
    summarizer = _get_local_summarizer()
    if summarizer is None:
        # fallback: return truncated cleaned text
        return text[:600]

    # chunk text to safe sizes
    chunks = _chunk_for_local_model(text, max_chars=1200)
    short_summaries = []
    for chunk in chunks:
        try:
            out = summarizer(chunk, max_length=180, min_length=30, do_sample=False)
            if isinstance(out, list) and out:
                short_summaries.append(out[0].get("summary_text", "").strip())
        except Exception as e:
            print("[WARN] local summarizer failed on chunk:", e)
            # fallback: use chunk head
            short_summaries.append(chunk[:300].strip())

    if not short_summaries:
        return text[:600]

    # combine chunk summaries into one text and produce one final short summary
    combined = " ".join(short_summaries)
    # try one final pass to condense combined string (if short enough)
    if len(combined) > 300:
        try:
            final = summarizer(combined, max_length=220, min_length=40, do_sample=False)
            if isinstance(final, list) and final:
                return final[0].get("summary_text", combined)
        except Exception as e:
            print("[WARN] final summarization pass failed:", e)

    return combined

def query_llm(prompt, context_text):
    """
    Send follow-up prompt to LLM with context.
    """
    if not API_KEY:
        print("[ERROR] OPENROUTER_API_KEY is not set. Export it before sending follow-up questions (see .env.example).")
        return "OPENROUTER_API_KEY is not set."
    full_prompt = f"{context_text}\n\nUser asks: {prompt}"
    print("[DEBUG] query_llm: sending to LLM, prompt len:", len(full_prompt))
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "HTTP-Referer": "http://localhost",
        "X-Title": "Accessibility Reader"
    }
    data = {
        "model": "x-ai/grok-4",
        "messages": [{"role": "user", "content": full_prompt}],
        "max_tokens": 500
    }
    try:
        response = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers=headers,
            json=data,
            timeout=20
        )
        response.raise_for_status()
        resp = response.json()["choices"][0]["message"]["content"]
        print("[DEBUG] query_llm: LLM responded, len=", len(resp))
        return resp
    except Exception as e:
        print("[ERROR] query_llm failed:", e)
        return "LLM query failed: " + str(e)

def follow_up_prompt(reader):
    speak("Ask your question now.")
    user_input = input("Your question: ")  # or via speech recognition
    context = reader.raw_text if not reader.SUMMARY_MODE else reader.summary_text
    answer = query_llm(user_input, context)
    speak(answer)

# ---------------------------
# READER CLASS
# ---------------------------
class Reader:
    def __init__(self, raw_text, quick_summary=""):
        self.raw_text = raw_text
        self.summary_text = quick_summary or ""
        self.SUMMARY_MODE = False  # default to raw text
        self.chunks = chunk_text(raw_text, max_length=1500)
        self.current_idx = 0
        self.current_filename = None
        self.mode = "RAW_MODE"  # either RAW_MODE or SUMMARY_MODE

    def compute_summary(self):
        if not self.summary_text:
            # this might be slow; caller should run in a thread if non-blocking is needed
            self.summary_text = summarize_text(self.raw_text)
        self.SUMMARY_MODE = True
        self.mode = "SUMMARY_MODE"
        self.chunks = chunk_text(self.summary_text, max_length=1500)
        self.current_idx = 0
        speak("Summary computed.")
        self.read_current()

    def read_current(self):
        if 0 <= self.current_idx < len(self.chunks):
            speak(self.chunks[self.current_idx])
        else:
            speak("No content to read.")

    def next_chunk(self):
        if self.current_idx < len(self.chunks) - 1:
            self.current_idx += 1
            self.read_current()
        else:
            speak("End of text reached.")

    def prev_chunk(self):
        if self.current_idx > 0:
            self.current_idx -= 1
            self.read_current()
        else:
            speak("Already at the beginning.")

    def toggle_summary(self):
        if not self.summary_text:
            self.compute_summary()
            return
        self.SUMMARY_MODE = not self.SUMMARY_MODE
        self.mode = "SUMMARY_MODE" if self.SUMMARY_MODE else "RAW_MODE"
        self.chunks = chunk_text(self.summary_text if self.SUMMARY_MODE else self.raw_text, max_length=1500)
        self.current_idx = 0
        speak("Switched mode.")
        self.read_current()

    def toggle_pause(self):
        # use the global paused event and engine_lock
        if paused.is_set():
            paused.clear()
            with engine_lock:
                try:
                    engine.stop()
                except Exception:
                    pass
            speak("Paused reading.")
        else:
            paused.set()
            speak("Resuming reading.")
            self.read_current()

# ---------------------------
# KEYBOARD NAVIGATION
# ---------------------------
def on_press(key):
    """
    Keyboard callback: uses global current_reader.
    """
    global TTS_SPEED, TTS_VOLUME, current_reader
    try:
        char = getattr(key, "char", None)
        print(f"[DEBUG] Key pressed: {char}")
        if not char:
            return

        hk = settings["hotkeys"]
        # navigation requires a loaded reader
        if char == hk.get("next"):
            if current_reader and paused.is_set():
                current_reader.next_chunk()
            else:
                speak("No document loaded. Press the read screen hotkey.")
        elif char == hk.get("previous"):
            if current_reader and paused.is_set():
                current_reader.prev_chunk()
            else:
                speak("No document loaded. Press the read screen hotkey.")
        elif char == hk.get("toggle_summary"):
            if current_reader:
                # if no summary computed yet, compute it in background
                def _ensure_and_toggle():
                    try:
                        with reader_lock:
                            rdr = current_reader
                        if not rdr:
                            speak("No document loaded.")
                            return
                        if not rdr.summary_text:
                            speak("Computing summary. Please wait.")
                            # compute summary (remote or local) and set it
                            summary = summarize_text(rdr.raw_text)
                            with reader_lock:
                                rdr.summary_text = summary
                        # toggle mode and speak first chunk
                        with reader_lock:
                            rdr.toggle_summary()
                    except Exception as e:
                        print("[ERROR] ensure_and_toggle:", e)
                        speak("Failed to compute summary.")
                threading.Thread(target=_ensure_and_toggle, daemon=True).start()
            else:
                speak("No document loaded.")
        elif char == hk.get("pause"):
            if current_reader:
                current_reader.toggle_pause()
            else:
                toggle_pause_tts(None)
        elif char == hk.get("follow_up"):
            if current_reader:
                follow_up_prompt(current_reader)
            else:
                speak("No document loaded.")
        elif char == hk.get("settings_menu"):
            settings_menu(current_reader)
        elif char == '+':   # speed up
            TTS_SPEED += 10
            settings["voice_rate"] = TTS_SPEED
            engine.setProperty('rate', TTS_SPEED)
            save_settings(settings)
            speak(f"Speed {TTS_SPEED} wpm.")
        elif char == '-':   # slow down
            TTS_SPEED -= 10
            settings["voice_rate"] = TTS_SPEED
            engine.setProperty('rate', TTS_SPEED)
            save_settings(settings)
            speak(f"Speed {TTS_SPEED} wpm.")
        elif char == 'v':   # volume up
            TTS_VOLUME = min(TTS_VOLUME + 0.1, 1.0)
            settings["voice_volume"] = TTS_VOLUME
            engine.setProperty('volume', TTS_VOLUME)
            save_settings(settings)
            speak(f"Volume {int(TTS_VOLUME*100)}%")
        elif char == 'c':   # volume down
            TTS_VOLUME = max(TTS_VOLUME - 0.1, 0.0)
            settings["voice_volume"] = TTS_VOLUME
            engine.setProperty('volume', TTS_VOLUME)
            save_settings(settings)
            speak(f"Volume {int(TTS_VOLUME*100)}%")
        elif char == hk.get("read-screen") or (hk.get("read_screen") and char == hk.get("read_screen")):
            speak("Capturing the active window now.")
            print("[DEBUG] read-screen hotkey pressed, starting capture thread")
            def _capture_and_load():
                try:
                    text = capture_active_window_text()
                    print(f"[DEBUG] captured text length: {len(text) if text else 0}")
                    if not text:
                        speak("No text detected on the active window.")
                        return
                    load_text_into_current_reader(text, filename=None, ask_for_summary=True)
                except Exception as e:
                    print("[ERROR] capture thread:", e)
                    speak("Error capturing the active window.")
            threading.Thread(target=_capture_and_load, daemon=True).start()
        elif char == hk.get("scan-math"):
            scan_screen_for_math(current_reader)
    except AttributeError:
        pass

def start_keyboard_listener(exit_event):
    # callback for keyboard events (only exit_event required)
    def callback(key):
        try:
            on_press(key)
        except Exception as e:
            print("Keyboard listener error:", e)
            exit_event.set()
    listener = keyboard.Listener(on_press=callback)
    listener.start()
    return listener
# ---------------------------
# VOICE COMMANDS
# ---------------------------
def listen_for_commands():
    """
    Voice thread now reads global current_reader. If none loaded, prompts user to press hotkey.
    """
    recognizer = sr.Recognizer()
    try:
        mic = sr.Microphone()
    except Exception as e:
        print(f"Voice thread error: {e}")
        return
    with mic as source:
        recognizer.adjust_for_ambient_noise(source)
        speak("Voice commands active.")
        while True:
            try:
                audio = recognizer.listen(source, timeout=5, phrase_time_limit=5)
                command = recognizer.recognize_google(audio).lower()
                if "next" in command:
                    if current_reader:
                        current_reader.next_chunk()
                    else:
                        speak("No document loaded. Press the read screen hotkey.")
                elif "previous" in command:
                    if current_reader:
                        current_reader.prev_chunk()
                    else:
                        speak("No document loaded.")
                elif "summary" in command:
                    if current_reader:
                        # same logic as hotkey: compute if missing then toggle
                        def _voice_summary():
                            with reader_lock:
                                rdr = current_reader
                            if not rdr:
                                speak("No document loaded.")
                                return
                            if not rdr.summary_text:
                                speak("Computing summary. Please wait.")
                                try:
                                    summary = summarize_text(rdr.raw_text)
                                    with reader_lock:
                                        rdr.summary_text = summary
                                except Exception as e:
                                    print("[ERROR] voice summary:", e)
                                    speak("Failed to compute summary.")
                                    return
                            with reader_lock:
                                rdr.toggle_summary()
                        threading.Thread(target=_voice_summary, daemon=True).start()
                    else:
                        speak("No document loaded.")
                elif "pause" in command:
                    if current_reader:
                        current_reader.toggle_pause()
                    else:
                        toggle_pause_tts(None)
                elif "resume" in command:
                    if current_reader:
                        current_reader.toggle_pause()
                    else:
                        toggle_pause_tts(None)
                elif "question" in command:
                    if current_reader:
                        follow_up_prompt(current_reader)
                    else:
                        speak("No document loaded.")
                elif "settings" in command:
                    settings_menu(current_reader)
                elif "read screen" in command or "read window" in command:
                    text = capture_active_window_text()
                    if text:
                        load_text_into_current_reader(text)
                    else:
                        speak("No text found on the active window.")
            except sr.WaitTimeoutError:
                continue
            except sr.UnknownValueError:
                continue
            except Exception as e:
                print(f"Voice thread exception: {e}")
                continue
#---------------------------
# PROCESSING
#---------------------------
# Only use your existing Reader, cache, chunking, and cleaning functions
def load_text_into_current_reader(raw_text, filename=None, ask_for_summary=True):
    """
    Cleans text, optionally computes (or prompts for) summary using LLM,
    initializes the global current_reader, and returns it.
    """
    global current_reader
    if not raw_text or not raw_text.strip():
        speak("No text provided to load.")
        return None

    # 1. Clean text
    cleaned_text = clean_text_with_local_model(raw_text)

    # 2. Try cache lookup (by cleaned text)
    key = hash_text(cleaned_text)
    cached = load_from_cache(key)

    if cached:
        raw_cached, summary_cached = cached["raw_text"], cached["summary"]
        # If cached raw differs or is empty, use cleaned_text anyway
        summary = summary_cached
        raw_to_use = raw_cached or cleaned_text
    else:
        raw_to_use = cleaned_text
        # Only run LLM summarization on user confirmation, otherwise use local fallback
        summary = ""  # will compute on demand

    # 3. Initialize Reader and assign to global
    reader = Reader(raw_to_use, quick_summary=summary)
    reader.current_filename = filename
    reader.mode = "SUMMARY_MODE" if reader.SUMMARY_MODE else "RAW_MODE"
    current_reader = reader

    speak("Document loaded.")
    # Display and speak the first portion of the text immediately
    if reader.raw_text:
        print("\n--- Document Preview ---\n")
        preview = reader.raw_text[:1000]  # first ~1000 chars
        print(preview + ("..." if len(reader.raw_text) > 1000 else ""))
        print("\n-------------------------\n")

        speak("Reading the beginning of the document.")
        reader.chunks = chunk_text(reader.raw_text, max_length=1500)
        reader.current_idx = 0
        reader.read_current()


    # 4. Ask user whether to compute an LLM summary (confirmation as required)
    if ask_for_summary:
        try:
            resp = input("Generate summary now? (y/n): ").strip().lower()
        except Exception:
            # fallback if input not available (e.g., headless) - use default setting
            resp = "y" if settings.get("default_output", "summary") == "summary" else "n"

        if resp in ("y", "yes"):
            # Compute summary — run in this thread (or spawn a thread if you want non-blocking)
            speak("Computing summary. Please wait.")
            # compute and set summary
            summary_text = summarize_text(raw_to_use)
            reader.summary_text = summary_text
            reader.SUMMARY_MODE = True
            reader.chunks = chunk_text(reader.summary_text, max_length=1500)
            reader.current_idx = 0
            reader.mode = "SUMMARY_MODE"
            # save to cache
            if settings.get("cache_enabled", True):
                save_to_cache(key, raw_to_use, summary_text)
            speak("Summary ready.")
            reader.read_current()
        else:
            # user declined summary — read first chunk of raw
            reader.SUMMARY_MODE = False
            reader.chunks = chunk_text(reader.raw_text, max_length=1500)
            reader.current_idx = 0
            reader.mode = "RAW_MODE"
            reader.read_current()
    else:
        # Not asking for confirmation — follow default
        if settings.get("default_output", "summary") == "summary":
            reader.compute_summary()
        else:
            reader.read_current()

    return reader


def chunk_text(text, max_length=1500):
    """Splits long text into chunks for LLM/local model."""
    words = text.split()
    chunks, current = [], []
    current_len = 0
    for word in words:
        current_len += len(word) + 1
        current.append(word)
        if current_len > max_length:
            chunks.append(" ".join(current))
            current = []
            current_len = 0
    if current:
        chunks.append(" ".join(current))
    return chunks


def capture_active_window_text():
    """
    Capture the active window, preprocess, OCR and return extracted text (or None).
    """
    print("[DEBUG] capture_active_window_text called")
    img = grab_active_window()
    if img is None:
        print("[DEBUG] no active window found; falling back to full screen capture")
        try:
            img = ImageGrab.grab()  # fallback to full screen
        except Exception as e:
            print(f"[ERROR] full screen grab failed: {e}")
            return None
    img = preprocess_image(img)
    # only upscale small images
    if img.width < 800 or img.height < 800:
        img = upscale_image(img, factor=2)
    # OCR with pytesseract
    try:
        text = pytesseract.image_to_string(img)
        print(f"[DEBUG] OCR returned {len(text)} chars")
        return text.strip() if text and text.strip() else None
    except Exception as e:
        print(f"[ERROR] OCR failed on active window: {e}")
        return None

def grab_active_window():
    win = gw.getActiveWindow()
    if not win:
        return None
    bbox = (win.left, win.top, win.right, win.bottom)
    return pyautogui.screenshot(region=bbox)

def preprocess_image(img: Image.Image) -> Image.Image:
    img = img.convert("L")
    enhancer = ImageEnhance.Contrast(img)
    img = enhancer.enhance(2.0)
    img = img.filter(ImageFilter.SHARPEN)
    return img

def upscale_image(img: Image.Image, factor=2) -> Image.Image:
    width, height = img.size
    img = img.resize((width*factor, height*factor), Image.LANCZOS)
    return img

#---------------------------
# MATH STUFF
#---------------------------

PIX2TEX_AVAILABLE = True

def scan_screen_for_math(reader=None):
    speak("Scanning active window for mathematical content...")
    img = grab_active_window()
    img = preprocess_image(img) if img else None
    if img and (img.width < 800 or img.height < 800):
        img = upscale_image(img)
    if img is None:
        speak("No active window found.")
        return
    temp_path = os.path.join(CACHE_DIR, "screen_math.png")
    img.save(temp_path)
    handle_math_image(temp_path, reader)

_pix2tex_model = None
_pix2tex_lock = threading.Lock()

def im2latex_recognize(image_path, timeout=30):
    global _pix2tex_model
    try:
        with _pix2tex_lock:
            if _pix2tex_model is None:
                try:
                    from pix2tex.cli import LatexOCR
                except Exception as e:
                    return None, f"pix2tex import failed: {e}"
                try:
                    _pix2tex_model = LatexOCR()  # heavy init once
                except Exception as e:
                    return None, f"pix2tex init failed: {e}"
        # model is ready, run recognition (no lock needed for most models, but add if required)
        from PIL import Image as PILImage
        latex = _pix2tex_model(PILImage.open(image_path))
        return {"latex": latex.strip(), "text": latex.strip(), "raw": {}}, None
    except Exception as e:
        return None, str(e)

def detect_math_in_text(text, min_hits=1):
    """Simple heuristic to check if text looks like math."""
    if not text:
        return False
    hits = len(re.findall(r'[=+\-*/^√∑∫π∞]', text))  # math symbols
    hits += len(re.findall(r'\d\s*/\s*\d', text))    # fractions like 1/2
    hits += len(re.findall(r'[a-zA-Z]\^\d', text))   # x^2
    return hits >= min_hits

def explain_latex_step_by_step(latex, context_text=None):
    """Send LaTeX to LLM and request step-by-step explanation."""
    prompt_parts = []
    prompt_parts.append("You are an excellent math teacher. The user is visually impaired; explain clearly, step-by-step, in plain language.")
    if context_text:
        prompt_parts.append(f"Context: {context_text}\n")
    prompt_parts.append("Here is the mathematical expression in LaTeX (or plain math):")
    prompt_parts.append(latex if latex else "<no-latex-provided>")
    prompt_parts.append(
        "\nTask:\n1) Parse the expression and give a plain English translation.\n"
        "2) Show step-by-step derivation or solution, describing each algebraic step and why.\n"
        "3) If it is an equation to solve, give the final answer and explain how to check it.\n"
        "4) Keep explanations concise but accessible for audio (short sentences, label steps).\n"
    )
    prompt = "\n\n".join(prompt_parts)
    response = query_llm(prompt, context_text="")
    return response

def handle_math_image(image_path, reader=None):
    """
    Detect math in an image and produce spoken step-by-step explanation.
    Uses pix2tex if available; otherwise falls back to OCR + heuristic + LLM.
    Cached by hash of image bytes or latex.
    """
    with open(image_path, "rb") as f:
        img_bytes = f.read()
    img_hash = hashlib.sha256(img_bytes).hexdigest()
    cache_key = hash_text("math_" + img_hash)

    cached = load_from_cache(cache_key)
    if cached:
        explanation = cached.get("summary") or cached.get("raw_text")
        speak("Loaded math explanation from cache.")
        speak(explanation)
        return explanation

    # Try pix2tex (LaTeX OCR)
    if PIX2TEX_AVAILABLE:
        result, err = im2latex_recognize(image_path)
        if result:
            latex = result.get("latex") or result.get("text")
            if latex and detect_math_in_text(latex):
                explanation = explain_latex_step_by_step(latex, context_text=reader.raw_text if reader else None)
                if explanation:
                    if settings.get("cache_enabled", True):
                        save_to_cache(cache_key, latex, explanation)
                    speak(explanation)
                    return explanation
        else:
            print(f"[pix2tex error] {err}")

    # Fallback: OCR with pytesseract
    ocr_text = pytesseract.image_to_string(Image.open(image_path))
    if detect_math_in_text(ocr_text):
        explanation = explain_latex_step_by_step(ocr_text, context_text=reader.raw_text if reader else None)
        if explanation and settings.get("cache_enabled", True):
            save_to_cache(cache_key, ocr_text, explanation)
        speak(explanation)
        return explanation

    speak("No mathematical expression detected in that region.")
    return None
# ---------------------------
# PROCESS INPUT
# ---------------------------
def process_input(file_path=None, url=None, image_path=None):
    """
    Extracts text from a PDF, image, or webpage, applies summarization, 
    caches results, and initializes the Reader with TTS and controls.
    """
    text = None

    # ---------------- PDF Extraction ----------------
    if file_path and file_path.lower().endswith('.pdf'):
        if OCR_ENABLED and is_scanned_pdf(file_path):
            speak("Detected scanned PDF. Using OCR...")
            text = ocr_pdf(file_path)
        else:
            text = extract_pdf_text(file_path)

    # ---------------- Image OCR Fallback ----------------
    if not text and OCR_ENABLED:
        if image_path:
            speak("Extracting text from image using OCR...")
            text = ocr_image(image_path)
        elif file_path:
            speak("Performing OCR on PDF fallback...")
            text = ocr_pdf(file_path)

    if not text:
        speak("No text could be extracted from the provided input.")
        return None, None, None

       # ---------------- CACHING & SUMMARIZATION ----------------
    key = hash_text(text)
    cached = load_from_cache(key)
    if cached:
        raw_text, summary = cached["raw_text"], cached["summary"]
        speak("Loaded text from cache.")
    else:
        raw_text = text
        # Try LLM summarization (this function already falls back to local_model_summarize on error)
        summary = summarize_text(text)
        # Save both raw and summary
        if settings.get("cache_enabled", True):
            save_to_cache(key, raw_text, summary)
        speak("Text processed and saved to cache.")

    # ---------------- INITIALIZE READER ----------------
    reader = Reader(raw_text, summary)
    # set reader to summary mode if we have a non-empty summary
    if summary and len(summary) > 10:
        reader.summary_text = summary
        reader.SUMMARY_MODE = True
        reader.mode = "SUMMARY_MODE"
        reader.chunks = chunk_text(summary, max_length=1500)
        reader.current_idx = 0
    else:
        reader.SUMMARY_MODE = False
        reader.mode = "RAW_MODE"
        reader.chunks = chunk_text(raw_text, max_length=1500)
        reader.current_idx = 0

    global current_reader
    current_reader = reader

    # Immediately show and speak summary (or a preview)
    print("\n--- Extracted & Cleaned Text (preview) ---\n")
    preview = cleaned_text[:1200] if len(cleaned_text := clean_text_with_local_model(raw_text)) > 0 else raw_text[:1200]
    print(preview + ("..." if len(raw_text) > 1200 else ""))
    print("\n--- Summary ---\n")
    print(summary[:2000] + ("..." if len(summary) > 2000 else ""))
    print("\n-------------------------------------------\n")

    speak("Starting reading. Here is the summary.")
    # Speak the first chunk of the summary (reader.read_current will queue the text via speak())
    reader.read_current()
    
    # ---------------- START LISTENERS ----------------
    exit_event = threading.Event()
    keyboard_listener = start_keyboard_listener(exit_event)
    voice_thread = threading.Thread(target=listen_for_commands, daemon=True)
    voice_thread.start()
     
    return raw_text, summary, reader, keyboard_listener, voice_thread, exit_event

# ---------------------------
# MAIN
# ---------------------------
if __name__ == "__main__":
    # Start in background and wait for user to press the read-screen hotkey
    speak("Accessibility reader started. Press the read screen hotkey to capture the active window.")
 
     # start listeners that operate on global current_reader
    exit_event = threading.Event()
    keyboard_listener = start_keyboard_listener(exit_event)
    voice_thread = threading.Thread(target=listen_for_commands, daemon=True)
    voice_thread.start()

 
    try:
        while not exit_event.is_set():
             time.sleep(1)
    except KeyboardInterrupt:
         exit_event.set()
    finally:
         keyboard_listener.stop()
         speech_queue.put(None)
         speech_queue.join()
         print("Exited cleanly")

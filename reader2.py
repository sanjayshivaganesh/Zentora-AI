"""
Accessibility Screen Reader - Active Window Capture & Summarization (DOM-first)

This is an updated script that attempts DOM / web extraction when the active
window looks like a browser, and falls back to OCR if DOM extraction fails.

Dependencies:
- pip install pyttsx3 pytesseract pdfplumber requests pynput Pillow pygetwindow pyautogui
- Optional: pip install pywinauto pypiwin32 transformers torch pix2tex beautifulsoup4

Config example (config.json):
{
  "hotkeys": { "read_screen": "r", "next": "n", "previous": "p", "toggle_summary": "s",
               "pause": " ", "follow_up": "q", "math": "x", "settings": "m" },
  "openrouter_api_key": "",
  "model": "x-ai/grok-4",
  "max_input_chars": 8000,
  "max_tokens": 500,
  "default_output": "summary",
  "ocr_language": "eng",
  "cache_enabled": true,
  "use_local_transformers": false,
  "enable_spellcheck": false
}

Environment:
- Prefer setting OPENROUTER_API_KEY in environment rather than in config.json.

This file replaces /mnt/data/script.py with DOM-first extraction behavior.
"""

import os
import sys
import time
import json
import hashlib
import threading
import queue
import re
import traceback
from datetime import datetime

# Core third-party libs
try:
    import pyttsx3
except Exception as e:
    print("[ERROR] pyttsx3 is required:", e)
    raise

try:
    import pytesseract
except Exception as e:
    pytesseract = None
    print("[WARN] pytesseract not available; OCR disabled:", e)

try:
    import pdfplumber
except Exception:
    pdfplumber = None

try:
    import requests
except Exception as e:
    print("[ERROR] requests required:", e)
    raise

try:
    from pynput import keyboard
except Exception as e:
    print("[ERROR] pynput required:", e)
    raise

from PIL import Image, ImageOps, ImageFilter, ImageEnhance
import pygetwindow as gw
import pyautogui

# Optional / lazy features
_have_pywinauto = False
_have_transformers = False
_have_pix2tex = False
_pix2tex_model = None
try:
    import win32gui
except Exception:
    win32gui = None

# Directories
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
CACHE_DIR = os.path.join(BASE_DIR, "cache")
OUTPUTS_DIR = os.path.join(BASE_DIR, "outputs")
os.makedirs(CACHE_DIR, exist_ok=True)
os.makedirs(OUTPUTS_DIR, exist_ok=True)

# Config / defaults
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
default_config = {
    "hotkeys": {
        "read_screen": "r",
        "next": "n",
        "previous": "p",
        "toggle_summary": "s",
        "pause": " ",
        "follow_up": "q",
        "math": "x",
        "settings": "m"
    },
    "openrouter_api_key": "",
    "model": "x-ai/grok-4",
    "max_input_chars": 8000,
    "max_tokens": 500,
    "default_output": "summary",
    "ocr_language": "eng",
    "cache_enabled": True,
     "local_summarizer_model": "sshleifer/distilbart-cnn-12-6",
    "use_local_transformers": False,
    "enable_spellcheck": False
}


def load_config():
    cfg = default_config.copy()
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            cfg.update(data)
        except Exception as e:
            print("[WARN] Failed to load config.json, using defaults:", e)
    env_key = os.getenv("OPENROUTER_API_KEY")
    if env_key:
        cfg["openrouter_api_key"] = env_key
    return cfg


def config_for_storage(cfg):
    """Copy safe to print or write. The OpenRouter key stays only in memory."""
    safe = dict(cfg)
    safe["openrouter_api_key"] = ""
    return safe


config = load_config()
if config.get("openrouter_api_key"):
    print("[INFO] OPENROUTER_API_KEY loaded ✓ (redacted)")
else:
    print("[WARN] OPENROUTER_API_KEY missing ❌ - remote LLM calls will fallback to local summary")

# Globals
reader_lock = threading.Lock()
current_doc = None
last_key_time = 0
debounce_interval = 0.2

# Utilities
def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print("[ERROR] saving JSON:", e)

def load_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None

# TTS
engine = pyttsx3.init()
engine.setProperty("rate", 150)
engine.setProperty("volume", 0.9)

speech_queue = queue.Queue()
paused_event = threading.Event()
paused_event.set()
tts_lock = threading.Lock()

def tts_worker():
    while True:
        item = speech_queue.get()
        if item is None:
            break
        text = item
        try:
            paused_event.wait()
            with tts_lock:
                engine.say(text)
                engine.runAndWait()
        except Exception as e:
            print("[ERROR] TTS error:", e)
            print(text)
        speech_queue.task_done()

tts_thread = threading.Thread(target=tts_worker, daemon=True)
tts_thread.start()

def speak(text):
    if not text:
        return
    speech_queue.put(text)

# Chunking
_SENT_SPLIT_RE = re.compile(r'(?<=[.!?])\s+')

def chunk_text(text, max_chars=1200):
    if not text:
        return []
    sentences = _SENT_SPLIT_RE.split(text)
    chunks = []
    cur = ""
    for s in sentences:
        if not s.strip():
            continue
        if len(cur) + len(s) + 1 <= max_chars:
            cur = (cur + " " + s).strip()
        else:
            if cur:
                chunks.append(cur.strip())
            cur = s.strip()
    if cur:
        chunks.append(cur.strip())
    return chunks

# Improved cleaning (heuristic)
def clean_text_simple(raw: str) -> str:
    if not raw:
        return ""
    text = raw.replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'[\x00-\x08\x0b-\x0c\x0e-\x1f]', ' ', text)
    repl = {
        'ﬁ': 'fi', 'ﬂ': 'fl', '—': '-', '–': '-', '“': '"', '”': '"',
        '´': "'", '‘': "'", '’': "'", '…': '...', '•': '-'
    }
    for a, b in repl.items():
        text = text.replace(a, b)
    text = re.sub(r'(?<=\w)[0O](?=\w)', 'o', text)
    text = re.sub(r'(?<=\w)[1lI](?=\w)', 'l', text)
    lines = []
    for ln in (l.strip() for l in text.splitlines()):
        if not ln:
            continue
        non_alnum = sum(1 for c in ln if not (c.isalnum() or c.isspace()))
        if non_alnum / max(1, len(ln)) > 0.42:
            continue
        tokens = ln.split()
        if len(tokens) > 5 and all(len(t) == 1 for t in tokens):
            continue
        ln = re.sub(r'(.)\1{4,}', r'\1\1\1', ln)
        ln = ln.strip(' -–—_:;,.')
        toks = []
        for t in ln.split():
            nonalpha = sum(1 for c in t if not c.isalpha())
            if nonalpha / max(1, len(t)) > 0.6 and len(t) > 3:
                continue
            toks.append(t)
        ln = " ".join(toks)
        if len(ln) < 3:
            continue
        lines.append(ln)
    cleaned = '\n'.join(lines)
    if config.get("enable_spellcheck", False):
        try:
            from spellchecker import SpellChecker
            sp = SpellChecker()
            def fix_token(tok):
                if len(tok) <= 2 or not tok.isalpha():
                    return tok
                if tok.lower() in sp:
                    return tok
                corr = sp.correction(tok)
                return corr if corr else tok
            out_lines = []
            for ln in cleaned.splitlines():
                fixed = " ".join(fix_token(t) for t in re.findall(r"[A-Za-z']+", ln))
                out_lines.append(fixed if fixed.strip() else ln)
            cleaned = "\n".join(out_lines)
        except Exception as e:
            print("[WARN] spellchecker unavailable:", e)
    cleaned = re.sub(r'\n{2,}', '\n\n', cleaned).strip()
    return cleaned

# Local summarizer (fast fallback + optional transformers)
_local_summarizer = None
_local_summarizer_lock = threading.Lock()
def local_summary(text, max_length=220):
    if not text:
        return ""
    # Quick heuristic summary to avoid delays
    sentences = _SENT_SPLIT_RE.split(text)
    if sentences and len(sentences) >= 3:
        return " ".join(sentences[:3])[:1000]
    # Optionally use transformers if enabled
    if not config.get("use_local_transformers", False):
        return text[:700]
    try:
        with _local_summarizer_lock:
            global _local_summarizer
            if _local_summarizer is None:
                try:
                    from transformers import pipeline
                    _local_summarizer = pipeline("summarization", model=config.get("local_summarizer_model"))
                except Exception as e:
                    _local_summarizer = None
                    print("[WARN] transformers summarizer unavailable:", e)
            if _local_summarizer:
                chunks = chunk_text(text, max_chars=1200)
                summaries = []
                for c in chunks:
                    try:
                        out = _local_summarizer(c, max_length=max_length, min_length=30, do_sample=False)
                        if isinstance(out, list) and out:
                            summaries.append(out[0].get("summary_text", "").strip())
                    except Exception as e:
                        print("[WARN] local summarizer chunk failed:", e)
                        summaries.append(c[:400])
                if summaries:
                    return " ".join(summaries)[:1000]
    except Exception as e:
        print("[WARN] local_summary error:", e)
    return text[:700]

# Document container
class Document:
    def __init__(self, raw_text: str, cleaned_text: str = "", summary: str = "", source: str = "unknown"):
        self.raw_text = raw_text or ""
        self.cleaned_text = cleaned_text or ""
        self.summary = summary or ""
        self.source = source
        self.chunks = []
        self.idx = 0
        self.mode = "summary" if (config.get("default_output") == "summary" and self.summary) else "raw"
        self.update_chunks()
    def update_chunks(self):
        txt = self.summary if self.mode == "summary" else self.cleaned_text or self.raw_text
        self.chunks = chunk_text(txt, max_chars=1200)
        if not self.chunks and txt:
            self.chunks = [txt[i:i+1200] for i in range(0, len(txt), 1200)]
        self.idx = 0
    def read_current(self):
        if not self.chunks:
            speak("No content to read.")
            return
        speak(self.chunks[self.idx])
    def next(self):
        if self.idx < len(self.chunks) - 1:
            self.idx += 1
            self.read_current()
        else:
            speak("End of text reached.")
    def prev(self):
        if self.idx > 0:
            self.idx -= 1
            self.read_current()
        else:
            speak("Already at the beginning.")
    def toggle_mode(self):
        if self.mode == "summary":
            self.mode = "raw"
        else:
            self.mode = "summary" if self.summary else "raw"
        self.update_chunks()
        self.read_current()
    def set_summary(self, summary_text):
        self.summary = summary_text or ""
        self.update_chunks()

# Cache helpers
def cache_file_for_text(text_hash: str):
    return os.path.join(CACHE_DIR, f"{text_hash}.json")
def load_from_cache(text_hash: str):
    path = cache_file_for_text(text_hash)
    return load_json(path)
def save_to_cache(text_hash: str, cleaned_text: str, summary: str, raw_text: str, meta=None):
    obj = {"raw_text": raw_text, "cleaned_text": cleaned_text, "summary": summary, "meta": meta or {}}
    path = cache_file_for_text(text_hash)
    save_json(path, obj)

# LLM wrappers
def call_llm_for_json(raw_text: str):
    api_key = config.get("openrouter_api_key") or os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        print("[WARN] No API key; skipping remote LLM call.")
        return None, None, "no_api_key"
    url = "https://api.openrouter.ai/v1/chat/completions"
    model = config.get("model", "x-ai/grok-4")
    max_input = int(config.get("max_input_chars", 8000))
    payload_text = raw_text[:max_input]
    instruction = (
        "You are an accessibility assistant for a blind user. "
        "Given the extracted raw text below, return a JSON object EXACTLY in the following shape:\n"
        '{"cleaned_text":"...","summary":"..."}\n'
        "cleaned_text: full cleaned normalized text; summary: concise 2-4 sentence summary. "
        "Return only the JSON object, nothing else.\n\n" + payload_text
    )
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    data = {"model": model, "messages": [{"role": "user", "content": instruction}], "max_tokens": int(config.get("max_tokens", 500))}
    try:
        print("[DEBUG] calling LLM for JSON (truncated input len=%d)" % len(payload_text))
        resp = requests.post(url, headers=headers, json=data, timeout=30)
        if resp.status_code != 200:
            print(f"[ERROR] LLM call status {resp.status_code}: {resp.text[:400]}")
            return None, None, f"http_{resp.status_code}"
        j = resp.json()
        content = j.get("choices", [{}])[0].get("message", {}).get("content")
        if not content:
            print("[ERROR] LLM returned no content:", j)
            return None, None, "no_content"
        try:
            parsed = json.loads(content.strip())
            cleaned = parsed.get("cleaned_text", "").strip()
            summary = parsed.get("summary", "").strip()
            return cleaned, summary, "ok"
        except Exception:
            m = re.search(r'\{.*\}', content, re.S)
            if m:
                try:
                    parsed = json.loads(m.group(0))
                    cleaned = parsed.get("cleaned_text", "").strip()
                    summary = parsed.get("summary", "").strip()
                    return cleaned, summary, "ok"
                except Exception:
                    pass
            print("[ERROR] LLM returned unparsable content; preview:", content[:400])
            return None, None, "parse_error"
    except requests.exceptions.RequestException as e:
        print("[ERROR] LLM request failed:", e)
        return None, None, "request_exception"
    except Exception as e:
        print("[ERROR] Unexpected LLM error:", e)
        return None, None, "unexpected_error"

def query_llm_plain(prompt: str, max_tokens=None):
    api_key = config.get("openrouter_api_key") or os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        return None, "no_api_key"
    url = "https://api.openrouter.ai/v1/chat/completions"
    model = config.get("model", "x-ai/grok-4")
    data = {"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": int(max_tokens or config.get("max_tokens", 500))}
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    try:
        resp = requests.post(url, headers=headers, json=data, timeout=30)
        if resp.status_code != 200:
            print(f"[ERROR] query_llm_plain status {resp.status_code}: {resp.text[:400]}")
            return None, f"http_{resp.status_code}"
        j = resp.json()
        content = j.get("choices", [{}])[0].get("message", {}).get("content")
        return content, "ok"
    except Exception as e:
        print("[ERROR] query_llm_plain failed:", e)
        return None, "error"

# DOM / Browser extraction helper
def extract_text_from_browser_via_dom(hwnd):
    """
    If the active window is a browser, try to extract the page URL via UIA and fetch page text.
    Returns text or None.
    """
    global _have_pywinauto
    try:
        if not _have_pywinauto:
            try:
                from pywinauto import Application
                _have_pywinauto = True
            except Exception as e:
                _have_pywinauto = False
                print("[WARN] pywinauto not available:", e)
        if not _have_pywinauto:
            return None
        from pywinauto import Application
        app = Application(backend="uia").connect(handle=hwnd, found_index=0)
        dlg = app.window(handle=hwnd)
        # Try to find an address bar edit control commonly present in Chromium-based browsers
        url = None
        try:
            descendants = dlg.descendants()
            for c in descendants:
                try:
                    ctrl_type = c.element_info.control_type
                    name = (c.element_info.name or "").lower()
                    if ctrl_type == "Edit" and ("address" in name or "url" in name or "search" in name):
                        txt = c.window_text()
                        if txt and ("http" in txt or "." in txt):
                            url = txt.strip()
                            break
                except Exception:
                    continue
        except Exception:
            pass

        # If we didn't find a URL via address bar heuristics, try to inspect title for " - " pattern (title - browser)
        if not url:
            try:
                title = dlg.window_text()
                # some titles include URLs in parentheses or " - "
                # not reliable; skip
            except Exception:
                title = ""

        if url:
            url = url.strip()
            print("[DEBUG] Found URL via UIA:", url[:200])
            # fetch page and extract visible text using BeautifulSoup if available
            try:
                resp = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
                if resp.status_code == 200:
                    html = resp.text
                    try:
                        from bs4 import BeautifulSoup
                        soup = BeautifulSoup(html, "html.parser")
                        for s in soup(["script", "style", "noscript", "header", "footer", "nav", "form", "aside"]):
                            s.extract()
                        text = soup.get_text(separator="\n")
                        cleaned = clean_text_simple(text)
                        return cleaned
                    except Exception:
                        # fallback strip tags
                        text = re.sub(r'<[^>]+>', ' ', html)
                        cleaned = clean_text_simple(text)
                        return cleaned
                else:
                    print("[WARN] fetch failed for URL", resp.status_code)
            except Exception as e:
                print("[WARN] HTTP fetch failed for URL:", e)
        # If URL not found, try to find a Document control inside the browser window via UIA
        try:
            descendants = dlg.descendants()
            texts = []
            for c in descendants:
                try:
                    ctrl_type = c.element_info.control_type
                    if ctrl_type in ("Document", "Text"):
                        txt = c.window_text()
                        if txt and len(txt.strip()) > 10:
                            texts.append(txt.strip())
                except Exception:
                    continue
            if texts:
                joined = "\n".join(texts)
                cleaned = clean_text_simple(joined)
                return cleaned or None
        except Exception:
            pass
    except Exception as e:
        print("[DEBUG] extract_text_from_browser_via_dom failed:", e)
    return None

# Foreground HWND
def get_foreground_hwnd():
    try:
        if win32gui:
            return win32gui.GetForegroundWindow()
    except Exception:
        pass
    return None

# Capture image & OCR utilities
def capture_active_window_image():
    try:
        win = gw.getActiveWindow()
        if not win:
            return None, None
        left = max(0, int(win.left))
        top = max(0, int(win.top))
        width = max(1, int(win.width))
        height = max(1, int(win.height))
        bbox = (left, top, left + width, top + height)
        img = pyautogui.screenshot(region=bbox)
        return img, bbox
    except Exception as e:
        print("[ERROR] capture_active_window_image failed:", e)
        return None, None

def preprocess_image_for_ocr(img):
    try:
        img = img.convert("L")
        img = ImageEnhance.Contrast(img).enhance(1.8)
        img = img.filter(ImageFilter.SHARPEN)
        return img
    except Exception as e:
        print("[WARN] preprocess_image_for_ocr failed:", e)
        return img

def ocr_image_to_text(img):
    if pytesseract is None:
        return None
    try:
        text = pytesseract.image_to_string(img, lang=config.get("ocr_language", "eng"))
        return text.strip() or None
    except Exception as e:
        print("[ERROR] pytesseract failed:", e)
        return None

# Math & pix2tex (unchanged)
def try_pix2tex_on_image(path):
    global _have_pix2tex, _pix2tex_model
    try:
        if not _have_pix2tex:
            try:
                from pix2tex.cli import LatexOCR
                _have_pix2tex = True
                _pix2tex_model = None
            except Exception as e:
                _have_pix2tex = False
                print("[WARN] pix2tex not available:", e)
        if not _have_pix2tex:
            return None, "pix2tex_missing"
        if _pix2tex_model is None:
            from pix2tex.cli import LatexOCR
            _pix2tex_model = LatexOCR()
        from PIL import Image as PILImage
        latex = _pix2tex_model(PILImage.open(path))
        return latex, None
    except Exception as e:
        print("[ERROR] pix2tex failed:", e)
        return None, str(e)

def math_flow_from_image(path, context_text=""):
    try:
        with open(path, "rb") as f:
            b = f.read()
        h = hashlib.sha256(b).hexdigest()
        cached = load_from_cache(h)
        if cached and cached.get("summary"):
            speak("Loaded math explanation from cache.")
            speak(cached["summary"])
            return
        latex, err = try_pix2tex_on_image(path)
        if latex:
            prompt = ("You are a patient math teacher explaining steps to a blind student. "
                      "Explain the following LaTeX expression step-by-step, clearly and in short sentences.\n\n" + latex)
            answer, status = query_llm_plain(prompt)
            if status == "ok" and answer:
                save_to_cache(h, latex, answer, latex, meta={"method": "pix2tex+llm"})
                speak(answer)
                return
        from PIL import Image as PILImage
        ocr_text = ocr_image_to_text(PILImage.open(path))
        if not ocr_text:
            speak("Could not detect mathematical expression in the image.")
            return
        prompt = ("You are a patient math teacher explaining steps to a blind student. "
                  "Explain the following mathematical expression or problem step-by-step in short sentences:\n\n" + ocr_text)
        answer, status = query_llm_plain(prompt)
        if status == "ok" and answer:
            save_to_cache(h, ocr_text, answer, ocr_text, meta={"method": "ocr+llm"})
            speak(answer)
            return
        speak("Math detected. Here is the OCR text.")
        speak(ocr_text[:800])
    except Exception as e:
        print("[ERROR] math_flow_from_image:", e)
        traceback.print_exc()
        speak("Math explanation failed.")

# Core capture pipeline (DOM-first)
def capture_and_process(active_only=True, ask_for_summary_immediately=False):
    global current_doc
    try:
        hwnd = get_foreground_hwnd()
        extracted = None
        method = "unknown"
        # 1) Try UIA extraction (generic)
        if hwnd:
            extracted = extract_text_via_uia(hwnd) if 'extract_text_via_uia' in globals() else None
        if extracted:
            method = "UIA"
        else:
            # 2) Try DOM / browser extraction (new)
            if hwnd:
                browser_text = extract_text_from_browser_via_dom(hwnd)
                if browser_text:
                    extracted = browser_text
                    method = "Web"
        # 3) OCR fallback
        if not extracted:
            img, bbox = capture_active_window_image()
            if img:
                method = "OCR"
                img_p = preprocess_image_for_ocr(img)
                extracted = ocr_image_to_text(img_p)
        if not extracted:
            speak("No text detected on the active window.")
            return
        cleaned_local = clean_text_simple(extracted)
        # Immediately present cleaned text to user
        try:
            print("\n--- CLEANED TEXT PREVIEW ---\n")
            print(cleaned_local[:2000] + ("..." if len(cleaned_local) > 2000 else ""))
            speak("Captured and cleaned. Reading cleaned text now.")
        except Exception:
            pass
        text_hash = sha256_text(cleaned_local)
        cached = load_from_cache(text_hash)
        if cached:
            print("[INFO] Loaded from cache")
            cleaned = cached.get("cleaned_text") or cleaned_local
            summary = cached.get("summary") or ""
            doc = Document(raw_text=extracted, cleaned_text=cleaned, summary=summary, source=method)
            with reader_lock:
                current_doc = doc
            timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
            try:
                open(os.path.join(OUTPUTS_DIR, f"{timestamp}_cleaned.txt"), "w", encoding="utf-8").write(cleaned)
                open(os.path.join(OUTPUTS_DIR, f"{timestamp}_summary.txt"), "w", encoding="utf-8").write(summary)
            except Exception:
                pass
            speak(f"Captured via {method}. Loaded from cache. Now reading.")
            doc.read_current()
            return
        # Not cached: set doc and read cleaned text immediately
        speak(f"Captured via {method}. Generating summary in background.")
        doc = Document(raw_text=extracted, cleaned_text=cleaned_local, summary="", source=method)
        with reader_lock:
            current_doc = doc
        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        try:
            open(os.path.join(OUTPUTS_DIR, f"{timestamp}_cleaned.txt"), "w", encoding="utf-8").write(cleaned_local)
        except Exception:
            pass
        doc.read_current()
        # Background LLM task
        def _llm_task():
            try:
                cleaned, summary, status = call_llm_for_json(cleaned_local)
                if status == "ok" and cleaned:
                    cleaned_use = cleaned or cleaned_local
                    summary_use = summary or local_summary(cleaned_use)
                else:
                    cleaned_use = cleaned_local
                    summary_use = local_summary(cleaned_local)
                if config.get("cache_enabled", True):
                    save_to_cache(text_hash, cleaned_use, summary_use, extracted, meta={"method": method, "llm_status": status})
                ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
                try:
                    open(os.path.join(OUTPUTS_DIR, f"{ts}_cleaned.txt"), "w", encoding="utf-8").write(cleaned_use)
                    open(os.path.join(OUTPUTS_DIR, f"{ts}_summary.txt"), "w", encoding="utf-8").write(summary_use)
                except Exception:
                    pass
                with reader_lock:
                    if current_doc and sha256_text(current_doc.cleaned_text) == text_hash:
                        current_doc.cleaned_text = cleaned_use
                        current_doc.summary = summary_use
                        current_doc.mode = "summary" if config.get("default_output") == "summary" else "raw"
                        current_doc.update_chunks()
                        speak("Summary ready.")
                        current_doc.read_current()
            except Exception as e:
                print("[ERROR] _llm_task failed:", e)
                traceback.print_exc()
                speak("Background summarization failed. Using local summary.")
        threading.Thread(target=_llm_task, daemon=True).start()
    except Exception as e:
        print("[ERROR] capture_and_process:", e)
        traceback.print_exc()
        speak("Capture failed.")

# Fallback generic UIA extraction (kept for compatibility)
def extract_text_via_uia(hwnd):
    global _have_pywinauto
    try:
        if not _have_pywinauto:
            try:
                from pywinauto import Application
                _have_pywinauto = True
            except Exception as e:
                _have_pywinauto = False
                print("[WARN] pywinauto not available:", e)
        if not _have_pywinauto:
            return None
        from pywinauto import Application
        app = Application(backend="uia").connect(handle=hwnd, found_index=0)
        dlg = app.window(handle=hwnd)
        texts = []
        try:
            descendants = dlg.descendants()
            for c in descendants:
                try:
                    ctrl_type = c.element_info.control_type
                    if ctrl_type in ("Text", "Document"):
                        txt = c.window_text()
                        if txt and len(txt.strip()) > 2:
                            texts.append(txt.strip())
                except Exception:
                    continue
        except Exception:
            try:
                t = dlg.window_text()
                if t:
                    texts.append(t)
            except Exception:
                pass
        joined = "\n".join(texts).strip()
        return joined or None
    except Exception as e:
        print("[DEBUG] UIA extraction failed:", e)
        return None

# Keyboard handling
def on_key_press(key):
    global last_key_time, current_doc
    try:
        now = time.time()
        if now - last_key_time < debounce_interval:
            return
        last_key_time = now
        char = getattr(key, "char", None)
        if not char:
            return
        hk = config.get("hotkeys", {})
        if char == hk.get("read_screen", "r"):
            speak("Capturing active window.")
            threading.Thread(target=capture_and_process, daemon=True).start()
        elif char == hk.get("next", "n"):
            with reader_lock:
                if current_doc:
                    current_doc.next()
                else:
                    speak("No document loaded.")
        elif char == hk.get("previous", "p"):
            with reader_lock:
                if current_doc:
                    current_doc.prev()
                else:
                    speak("No document loaded.")
        elif char == hk.get("toggle_summary", "s"):
            with reader_lock:
                if current_doc:
                    if not current_doc.summary:
                        speak("Computing summary. Please wait.")
                        def _comp():
                            txt = current_doc.cleaned_text or current_doc.raw_text
                            text_hash = sha256_text(txt)
                            cleaned, summary, status = call_llm_for_json(txt)
                            if status != "ok" or not summary:
                                summary = local_summary(txt)
                                cleaned = cleaned or txt
                            if config.get("cache_enabled", True):
                                save_to_cache(text_hash, cleaned, summary, current_doc.raw_text, meta={"llm_status": status})
                            with reader_lock:
                                current_doc.set_summary(summary)
                                current_doc.mode = "summary"
                                current_doc.update_chunks()
                                speak("Summary ready.")
                                current_doc.read_current()
                        threading.Thread(target=_comp, daemon=True).start()
                    else:
                        current_doc.toggle_mode()
                else:
                    speak("No document loaded.")
        elif char == hk.get("pause", " "):
            if paused_event.is_set():
                paused_event.clear()
                with tts_lock:
                    try:
                        engine.stop()
                    except Exception:
                        pass
                speak("Paused reading.")
            else:
                paused_event.set()
                speak("Resuming reading.")
                with reader_lock:
                    if current_doc:
                        current_doc.read_current()
        elif char == hk.get("follow_up", "q"):
            with reader_lock:
                if not current_doc:
                    speak("No document loaded.")
                    return
                speak("Please enter your question in the console.")
            def _ask():
                try:
                    q = input("Your question: ")
                    ctx = current_doc.summary if current_doc.summary else current_doc.cleaned_text or current_doc.raw_text
                    prompt = f"Context:\n{ctx}\n\nUser question: {q}"
                    answer, status = query_llm_plain(prompt)
                    if status != "ok" or not answer:
                        ans = local_summary(q + "\n\n" + (ctx[:2000]))
                        speak(ans)
                    else:
                        speak(answer)
                except Exception as e:
                    print("[ERROR] follow_up _ask:", e)
                    speak("Failed to get an answer.")
            threading.Thread(target=_ask, daemon=True).start()
        elif char == hk.get("math", "x"):
            speak("Capturing image for math detection.")
            img, bbox = capture_active_window_image()
            if not img:
                speak("Could not capture window.")
                return
            tmpfn = os.path.join(CACHE_DIR, f"math_{int(time.time())}.png")
            try:
                img.save(tmpfn)
            except Exception:
                pass
            threading.Thread(target=math_flow_from_image, args=(tmpfn, current_doc.cleaned_text if current_doc else ""), daemon=True).start()
        elif char == hk.get("settings", "m"):
            def settings_cli():
                speak("Opening settings.")
                print("\n--- SETTINGS ---")
                print("1) Show current config")
                print("2) Toggle default output (summary/raw)")
                print("3) Toggle cache enabled")
                print("0) Exit")
                try:
                    choice = input("Choice: ").strip()
                except Exception:
                    choice = "0"
                if choice == "1":
                    print(json.dumps(config_for_storage(config), indent=2))
                elif choice == "2":
                    config["default_output"] = "raw" if config.get("default_output") == "summary" else "summary"
                    print("default_output set to", config["default_output"])
                elif choice == "3":
                    config["cache_enabled"] = not config.get("cache_enabled", True)
                    print("cache_enabled:", config["cache_enabled"])
                speak("Exiting settings.")
                try:
                    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                        json.dump(config_for_storage(config), f, indent=2)
                except Exception as e:
                    print("[WARN] could not save config:", e)
            threading.Thread(target=settings_cli, daemon=True).start()
    except Exception:
        traceback.print_exc()

# Start listener
def start_listeners():
    listener = keyboard.Listener(on_press=on_key_press)
    listener.start()
    return listener

def main():
    print("[INFO] Accessibility reader starting. Hotkey to capture active window:", config.get("hotkeys", {}).get("read_screen", "r"))
    speak("Accessibility reader started. Press the read screen hotkey to capture the active window.")
    listener = start_listeners()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("[INFO] Shutting down...")
    finally:
        try:
            listener.stop()
        except Exception:
            pass
        speech_queue.put(None)
        tts_thread.join(timeout=5)
        print("[INFO] Exited cleanly.")

if __name__ == "__main__":
    main()
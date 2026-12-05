import os
import sys
import time
import json
import hashlib
import threading
import queue
import re
import traceback
import builtins
from enum import Enum
from datetime import datetime, timezone
from collections import OrderedDict


def log(stage, message, status="INFO", state=None):
    """
    Structured logger for all subsystems.
    """
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    state_str = f" state={state}" if state else ""
    builtins.print(f"[{ts}] [{status}] [{stage}]{state_str} {message}")


def print(*args, **kwargs):
    """
    Backward-compatible structured logging bridge.
    Existing print calls are routed into structured logs.
    """
    sep = kwargs.get("sep", " ")
    msg = sep.join(str(a) for a in args)
    log("GENERAL", msg, status="INFO")

# Import Zentora pipeline
try:
    from zentora.pipeline import ZentoraPipeline
    _have_zentora = True
except ImportError as e:
    print(f"[ERROR] Failed to import Zentora pipeline: {e}")
    print("[ERROR] Please ensure zentora/ directory is present")
    _have_zentora = False

try:
    import pyttsx3
    # Test TTS availability immediately
    try:
        test_init = pyttsx3.init()
        voices = test_init.getProperty("voices")
        for v in voices:
            print("Voice:", v.id, v.name)
        # Pick a different one by index
        if voices:
            test_init.setProperty("voice", voices[0].id)
        test_init.setProperty("rate", 150)
        test_init.setProperty("volume", 0.9)
        # Try to get available voices (this tests if TTS is actually working)
        voices = test_init.getProperty('voices')
        print(f"[INFO] TTS initialized. Available voices: {len(voices) if voices else 0}")
        test_init.stop()
    except Exception as e:
        print(f"[WARN] TTS initialization test failed: {e}")
        print("[WARN] Text-to-speech may not work properly on this system")
except Exception as e:
    print("[ERROR] pyttsx3 is required:", e)
    print("[ERROR] Please install pyttsx3: pip install pyttsx3")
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

_have_pywinauto = False
_have_transformers = False
_have_pix2tex = False
_pix2tex_model = None
try:
    import win32gui
except Exception:
    win32gui = None

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
CACHE_DIR = os.path.join(BASE_DIR, "cache")
OUTPUTS_DIR = os.path.join(BASE_DIR, "outputs")
os.makedirs(CACHE_DIR, exist_ok=True)
os.makedirs(OUTPUTS_DIR, exist_ok=True)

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
        "settings": "m",
        "stop_and_summarize": "t",
        "what_changed": "c"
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
    "enable_spellcheck": False,
    "use_remote_llm": False  # Disable remote LLM by default for speed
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

reader_lock = threading.Lock()
current_doc = None
last_key_time = 0
debounce_interval = 0.2
_summary_prompted_this_session = False  # Track if summary prompt was shown

# Global flag to allow temporarily disabling hotkeys if needed
hotkeys_enabled = True


class PipelineState(str, Enum):
    IDLE = "IDLE"
    CAPTURING = "CAPTURING"
    PROCESSING = "PROCESSING"
    SPEAKING = "SPEAKING"
    ERROR = "ERROR"


class Orchestrator:
    def __init__(self):
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._state = PipelineState.IDLE
        self._active_task = None

    def get_state(self):
        with self._state_lock:
            return self._state

    def _set_state(self, state, task_name=None):
        with self._state_lock:
            self._state = state
            self._active_task = task_name
        log("PIPELINE", f"Transition -> {state.value} (task={task_name})", status="STATE", state=state.value)

    def run(self, task_name, func, *args, target_state=PipelineState.PROCESSING, **kwargs):
        if not self._lock.acquire(blocking=False):
            log(
                "PIPELINE",
                f"Task '{task_name}' blocked; '{self._active_task}' running",
                status="FAILURE",
                state=self.get_state().value
            )
            return None

        log("PIPELINE", f"Task '{task_name}' start", status="START", state=target_state.value)
        self._set_state(target_state, task_name)
        try:
            result = func(*args, **kwargs)
            log("PIPELINE", f"Task '{task_name}' success", status="SUCCESS", state=target_state.value)
            return result
        except Exception as e:
            self._set_state(PipelineState.ERROR, task_name)
            log("PIPELINE", f"Task '{task_name}' failure: {e}", status="FAILURE", state=PipelineState.ERROR.value)
            traceback.print_exc()
            return None
        finally:
            self._set_state(PipelineState.IDLE, None)
            self._lock.release()


orchestrator = Orchestrator()
api_lock = threading.Lock()
speech_queue_lock = threading.Lock()


def execute_controlled(task_name, func, target_state=PipelineState.PROCESSING, threaded=True):
    """
    Gate task execution through orchestrator state + lock to avoid conflicting operations.
    """
    if orchestrator.get_state() != PipelineState.IDLE:
        print(
            f"[ORCHESTRATOR] Hotkey action '{task_name}' blocked; "
            f"state={orchestrator.get_state().value}, active={orchestrator._active_task}."
        )
        return False

    if threaded:
        try:
            threading.Thread(
                target=lambda: orchestrator.run(task_name, func, target_state=target_state),
                daemon=True
            ).start()
            return True
        except Exception as e:
            print(f"[ERROR] Failed to start controlled task '{task_name}': {e}")
            return False

    orchestrator.run(task_name, func, target_state=target_state)
    return True

# Initialize Zentora pipeline
zentora_pipeline = None
if _have_zentora:
    try:
        zentora_pipeline = ZentoraPipeline()
        print("[INFO] Zentora AI pipeline initialized")
    except Exception as e:
        print(f"[ERROR] Failed to initialize Zentora pipeline: {e}")
        traceback.print_exc()
        zentora_pipeline = None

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


def safe_subsystem_call(subsystem_name, operation_name, func, fallback=None, *args, **kwargs):
    """
    Unified fault isolation wrapper for subsystem calls.
    Any exception is logged and converted to a safe fallback value.
    """
    log(subsystem_name, f"{operation_name} start", status="START")
    try:
        result = func(*args, **kwargs)
        log(subsystem_name, f"{operation_name} success", status="SUCCESS")
        return result
    except Exception as e:
        log(subsystem_name, f"{operation_name} failure: {e}", status="FAILURE")
        traceback.print_exc()
        return fallback


def call_with_timeout(timeout_sec, func, fallback=None, *args, **kwargs):
    """
    Execute a function with timeout protection and safe fallback.
    """
    holder = {"done": False, "value": fallback, "err": None}

    def _runner():
        try:
            holder["value"] = func(*args, **kwargs)
            holder["done"] = True
        except Exception as e:
            holder["err"] = e
            holder["done"] = True

    t = threading.Thread(target=_runner, daemon=True)
    t.start()
    t.join(timeout=timeout_sec)

    if t.is_alive():
        return fallback, "timeout"
    if holder["err"] is not None:
        return fallback, "error"
    return holder["value"], "ok"

# Initialize TTS engine with error handling
engine = None
TTS_QUEUE_MAXSIZE = 100
TTS_MAX_TEXT_LEN = 4000
TTS_RUN_TIMEOUT_SEC = 20


def _init_tts_engine():
    """Initialize a fresh TTS engine instance with standard properties."""
    eng = pyttsx3.init()
    eng.setProperty("rate", 150)
    eng.setProperty("volume", 0.9)
    return eng


def _ensure_tts_engine():
    """Ensure global TTS engine is available and usable."""
    global engine
    if engine is not None:
        return True
    try:
        print("[TTS] Engine missing; initializing.")
        engine = _init_tts_engine()
        print("[TTS] Engine initialized.")
        return True
    except Exception as e:
        print(f"[TTS] Engine initialization failed: {e}")
        traceback.print_exc()
        engine = None
        return False


def _reinitialize_tts_engine(reason="unknown"):
    """Hard-reset the TTS engine after failures/timeouts."""
    global engine
    print(f"[TTS] Reinitializing engine. Reason: {reason}")
    try:
        if engine is not None:
            try:
                engine.stop()
            except Exception:
                pass
    finally:
        engine = None
    return _ensure_tts_engine()


def _run_engine_with_timeout(timeout_sec=TTS_RUN_TIMEOUT_SEC):
    """
    Run engine.runAndWait with timeout protection.
    Returns True on success, False on timeout/failure.
    """
    if engine is None:
        return False

    err_holder = {"error": None}

    def _runner():
        try:
            engine.runAndWait()
        except Exception as e:
            err_holder["error"] = e

    run_thread = threading.Thread(target=_runner, daemon=True)
    run_thread.start()
    run_thread.join(timeout=timeout_sec)

    if run_thread.is_alive():
        print(f"[TTS] runAndWait timeout after {timeout_sec}s; forcing engine reset.")
        try:
            engine.stop()
        except Exception:
            pass
        return False

    if err_holder["error"] is not None:
        print(f"[TTS] runAndWait error: {err_holder['error']}")
        return False

    return True


try:
    engine = _init_tts_engine()
    print("[INFO] TTS engine initialized successfully")
except Exception as e:
    print(f"[ERROR] Failed to initialize TTS engine: {e}")
    traceback.print_exc()
    engine = None

speech_queue = queue.Queue(maxsize=TTS_QUEUE_MAXSIZE)
paused_event = threading.Event()
paused_event.set()  # Start unpaused
tts_lock = threading.Lock()
_tts_worker_running = False

def tts_worker():
    """Background worker thread for text-to-speech processing."""
    global engine, _tts_worker_running
    _tts_worker_running = True
    print(f"[TTS] Worker thread started (max queue size={TTS_QUEUE_MAXSIZE})")
    
    while True:
        item = None
        try:
            # Use blocking get instead of timeout to avoid issues
            item = speech_queue.get()
            
            if item is None:
                print("[TTS] Worker received shutdown signal")
                break
            
            try:
                if isinstance(item, dict):
                    text = item.get("text", "")
                    announce_progress = item.get("announce_progress", False)
                    chunk_num = item.get("chunk_num", 0)
                    total_chunks = item.get("total_chunks", 0)
                else:
                    text = item
                    announce_progress = False
                    chunk_num = 0
                    total_chunks = 0
                
                if not text or not text.strip():
                    print("[TTS] Skipping empty queue item")
                    continue
                
                print(f"[TTS] Dequeued text ({len(text)} chars). Queue size now: {speech_queue.qsize()}")
                
                # Wait for pause event (blocks if paused)
                paused_event.wait()
                
                # Ensure engine exists
                if not _ensure_tts_engine():
                    print(f"[TTS] Cannot speak; engine unavailable. Text preview: {text[:200]}")
                    continue
                
                with tts_lock:
                    try:
                        # Ensure engine is still valid
                        if not _ensure_tts_engine():
                            print("[TTS] Engine unavailable in critical section; skipping item.")
                            continue
                        
                        if announce_progress and total_chunks > 1:
                            progress_text = f"Paragraph {chunk_num + 1} of {total_chunks}. {text}"
                            print(f"[TTS] Speaking progress chunk {chunk_num + 1}/{total_chunks}")
                            engine.say(progress_text)
                        else:
                            print(f"[TTS] Speaking text: {text[:50]}...")
                            engine.say(text)
                        
                        ok = _run_engine_with_timeout(TTS_RUN_TIMEOUT_SEC)
                        if not ok:
                            # Try one recovery run after full engine reset
                            if _reinitialize_tts_engine("runAndWait timeout/failure"):
                                if announce_progress and total_chunks > 1:
                                    progress_text = f"Paragraph {chunk_num + 1} of {total_chunks}. {text}"
                                    engine.say(progress_text)
                                else:
                                    engine.say(text)
                                ok = _run_engine_with_timeout(TTS_RUN_TIMEOUT_SEC)
                            if not ok:
                                print(f"[TTS] Failed to speak after recovery. Text preview: {text[:200]}")
                            else:
                                print("[TTS] Spoke text successfully after recovery")
                        else:
                            print("[TTS] Finished speaking text")
                    except Exception as e:
                        print(f"[ERROR] TTS engine critical error: {e}")
                        traceback.print_exc()
                        _reinitialize_tts_engine("critical worker exception")
                        print(f"[FALLBACK] Text (first 200 chars): {text[:200]}")
            except Exception as e:
                print(f"[ERROR] TTS processing error: {e}")
                traceback.print_exc()
                print(f"[FALLBACK] Text (first 200 chars): {text[:200]}")
        except Exception as e:
            print(f"[ERROR] TTS worker error: {e}")
            traceback.print_exc()
        finally:
            if item is not None:
                try:
                    speech_queue.task_done()
                except Exception:
                    pass
    
    _tts_worker_running = False
    print("[TTS] Worker thread stopped")

# Start TTS worker thread
tts_thread = threading.Thread(target=tts_worker, daemon=True)
tts_thread.start()

# Wait a moment to ensure thread starts
time.sleep(0.2)
if not _tts_worker_running:
    print("[WARN] TTS worker thread may not have started properly")
else:
    print("[INFO] TTS worker thread is running")

def test_tts():
    """Test TTS functionality."""
    global engine
    try:
        if not _ensure_tts_engine():
            print("[ERROR] TTS engine unavailable for test")
            return False
        
        # Test direct speech
        print("[INFO] Testing direct TTS...")
        test_text = "Test"
        with tts_lock:
            engine.say(test_text)
            if not _run_engine_with_timeout(TTS_RUN_TIMEOUT_SEC):
                _reinitialize_tts_engine("direct test failure")
                return False
        print("[INFO] Direct TTS test successful")
        
        # Test queue-based speech
        print("[INFO] Testing queue-based TTS...")
        speak("Queue test")
        time.sleep(1)
        print(f"[INFO] Queue size after test: {speech_queue.qsize()}")
        return True
    except Exception as e:
        print(f"[ERROR] TTS test failed: {e}")
        traceback.print_exc()
        return False

def speak(text, announce_progress=False, chunk_num=0, total_chunks=0):
    """Queue text for speech synthesis."""
    if text is None:
        print("[WARN] speak() called with None")
        return

    text = str(text).strip()
    if not text:
        print("[WARN] speak() called with empty text")
        return

    # Prevent massive queue items from impacting stability.
    if len(text) > TTS_MAX_TEXT_LEN:
        print(f"[TTS] Truncating text from {len(text)} to {TTS_MAX_TEXT_LEN} chars before enqueue")
        text = text[:TTS_MAX_TEXT_LEN]
    
    print(f"[SPEAK] Queuing text ({len(text)} chars): {text[:100]}...")
    
    try:
        with speech_queue_lock:
            # Prevent queue overflow by dropping oldest pending entry.
            if speech_queue.full():
                try:
                    dropped = speech_queue.get_nowait()
                    speech_queue.task_done()
                    dropped_preview = ""
                    if isinstance(dropped, dict):
                        dropped_preview = str(dropped.get("text", ""))[:60]
                    else:
                        dropped_preview = str(dropped)[:60]
                    print(f"[TTS] Queue full. Dropped oldest item: {dropped_preview}")
                except queue.Empty:
                    pass
                except Exception as e:
                    print(f"[WARN] Failed to drop oldest TTS queue item: {e}")

            if announce_progress:
                speech_queue.put_nowait({
                    "text": text,
                    "announce_progress": True,
                    "chunk_num": chunk_num,
                    "total_chunks": total_chunks
                })
            else:
                speech_queue.put_nowait(text)
        print(f"[SPEAK] Text queued successfully. Queue size: {speech_queue.qsize()}")
    except Exception as e:
        print(f"[ERROR] Failed to queue text for speech: {e}")
        traceback.print_exc()

_SENT_SPLIT_RE = re.compile(r'(?<=[.!?])\s+')
_PARAGRAPH_SPLIT_RE = re.compile(r'\n\s*\n+')

def chunk_text(text, max_chars=1200):
    """
    Chunk text by paragraphs first, then by sentences if paragraphs are too long.
    """
    if not text:
        return []
    
    # First, split by paragraphs
    paragraphs = _PARAGRAPH_SPLIT_RE.split(text)
    chunks = []
    cur = ""
    
    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        
        # If paragraph fits, add it
        if len(cur) + len(para) + 2 <= max_chars:
            cur = (cur + "\n\n" + para).strip() if cur else para
        else:
            # Save current chunk if it exists
            if cur:
                chunks.append(cur.strip())
            
            # If paragraph is too long, split by sentences
            if len(para) > max_chars:
                sentences = _SENT_SPLIT_RE.split(para)
                cur = ""
                for s in sentences:
                    s = s.strip()
                    if not s:
                        continue
                    if len(cur) + len(s) + 1 <= max_chars:
                        cur = (cur + " " + s).strip() if cur else s
                    else:
                        if cur:
                            chunks.append(cur.strip())
                        cur = s.strip()
            else:
                cur = para
    
    if cur:
        chunks.append(cur.strip())
    
    return chunks if chunks else [text]

def clean_text_simple(raw: str) -> str:
    """
    Aggressive cleaning to remove UI chrome, preserve math/science notation, detect headings.
    """
    if not raw:
        return ""
    text = raw.replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'[\x00-\x08\x0b-\x0c\x0e-\x1f]', ' ', text)
    
    # Character replacements
    repl = {
        'ﬁ': 'fi', 'ﬂ': 'fl', '—': '-', '–': '-', '"': '"', '"': '"',
        '´': "'", ''': "'", ''': "'", '…': '...', '•': '-'
    }
    for a, b in repl.items():
        text = text.replace(a, b)
    
    # Common OCR fixes (but preserve math symbols)
    text = re.sub(r'(?<=\w)[0O](?=\w)', 'o', text)
    text = re.sub(r'(?<=\w)[1lI](?=\w)', 'l', text)

    # Patterns to remove (UI chrome, navigation, timestamps, URLs)
    ui_patterns = [
        r'https?://[^\s]+',  # URLs
        r'www\.[^\s]+',  # URLs without protocol
        r'\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM|am|pm)?\b',  # Timestamps
        r'\b(?:Home|Back|Forward|Refresh|Menu|Settings|Options|File|Edit|View|Help|Close|Minimize|Maximize)\b',
        r'\b(?:Click|Button|Link|Tab|Page|Next|Previous|Search|Go|Submit|Cancel)\b',
        r'^\s*(?:Skip|Jump|Navigate|Accessibility|Menu|Navigation)\s*$',
        r'^\s*[A-Z][a-z]+\s+(?:Page|Tab|Window|Document)\s*$',
    ]
    
    lines = []
    for ln in (l.strip() for l in text.splitlines()):
        if not ln:
            continue
        
        # Remove UI patterns
        for pattern in ui_patterns:
            ln = re.sub(pattern, '', ln, flags=re.IGNORECASE)
        
        ln = ln.strip()
        if not ln:
            continue
        
        # Skip lines that are mostly non-alphanumeric (but preserve math)
        # Math detection: contains common math symbols
        has_math = bool(re.search(r'[+\-*/=<>≤≥±×÷∑∏∫√∞αβγπθλμ]', ln))
        
        if not has_math:
            non_alnum = sum(1 for c in ln if not (c.isalnum() or c.isspace() or c in '.,;:!?()[]{}'))
            if non_alnum / max(1, len(ln)) > 0.35:
                continue
        
        # Skip single-character lines (OCR artifacts)
        if len(ln.strip()) == 1 and not ln.strip().isdigit():
            continue
        
        # Skip lines that are all single characters separated by spaces
        tokens = ln.split()
        if len(tokens) > 5 and all(len(t) == 1 for t in tokens) and not has_math:
            continue
        
        # Remove excessive repetition
        ln = re.sub(r'(.)\1{4,}', r'\1\1\1', ln)
        ln = ln.strip(' -–—_:;,.')
        
        # Filter out garbage tokens (but preserve math/scientific notation)
        toks = []
        for t in ln.split():
            # Preserve math expressions, scientific notation, units
            if has_math or re.match(r'^[\d+\-*/=<>≤≥±×÷∑∏∫√∞αβγπθλμ().,]+$', t):
                toks.append(t)
                continue
            if re.match(r'^\d+[eE][+-]?\d+$', t):  # Scientific notation
                toks.append(t)
                continue
            if re.match(r'^\d+\.?\d*\s*(?:cm|mm|m|km|kg|g|mg|s|min|h|Hz|MHz|GHz|V|A|W|J|N|Pa|°C|°F|%|rad|deg)$', t, re.IGNORECASE):
                toks.append(t)
                continue
            
            # Filter garbage tokens
            nonalpha = sum(1 for c in t if not c.isalpha())
            if nonalpha / max(1, len(t)) > 0.6 and len(t) > 3 and not has_math:
                continue
            toks.append(t)
        
        ln = " ".join(toks)
        if len(ln) < 2:
            continue
        
        # Detect headings (short lines, all caps, or numbered)
        is_heading = False
        if len(ln) < 80 and (ln.isupper() or re.match(r'^\d+[\.\)]\s+', ln) or re.match(r'^[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*$', ln)):
            is_heading = True
            ln = f"Heading: {ln}"
        
        lines.append(ln)

    cleaned = '\n'.join(lines)

    # Detect many short lines (one-word-per-line) and collapse to continuous paragraphs
    try:
        split_lines = [l for l in cleaned.splitlines() if l.strip()]
        if len(split_lines) >= 3:  # Lower threshold for better paragraph detection
            # Count lines that are very short (likely OCR artifacts)
            short_lines = sum(1 for l in split_lines if len(l.split()) <= 3 and not l.startswith("Heading:"))
            short_frac = short_lines / len(split_lines)
            
            # If more than 30% are short lines, likely OCR one-word-per-line issue
            if short_frac > 0.3:
                # Group lines into paragraphs
                paragraphs = []
                current_para = []
                
                for line in split_lines:
                    line = line.strip()
                    if not line:
                        if current_para:
                            paragraphs.append(" ".join(current_para))
                            current_para = []
                        continue
                    
                    # If line is a heading or very long, it's likely a paragraph break
                    if line.startswith("Heading:") or len(line.split()) > 15:
                        if current_para:
                            paragraphs.append(" ".join(current_para))
                            current_para = []
                        paragraphs.append(line)
                    else:
                        current_para.append(line)
                
                # Add remaining paragraph
                if current_para:
                    paragraphs.append(" ".join(current_para))
                
                # Join paragraphs with double newlines
                cleaned = "\n\n".join(paragraphs)
                # Clean up excessive whitespace
                cleaned = re.sub(r'[ \t]+', ' ', cleaned)  # Multiple spaces/tabs to single space
                cleaned = re.sub(r'\n{3,}', '\n\n', cleaned)  # Multiple newlines to double
                cleaned = cleaned.strip()
                
                print(f"[INFO] Collapsed {len(split_lines)} lines into {len(paragraphs)} paragraphs")
    except Exception as e:
        print(f"[WARN] Paragraph detection failed: {e}")
        pass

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
                if ln.startswith("Heading:"):
                    out_lines.append(ln)
                    continue
                fixed = " ".join(fix_token(t) for t in re.findall(r"[A-Za-z']+", ln))
                out_lines.append(fixed if fixed.strip() else ln)
            cleaned = "\n".join(out_lines)
        except Exception as e:
            print("[WARN] spellchecker unavailable:", e)

    # Final paragraph formatting
    cleaned = re.sub(r'\n{2,}', '\n\n', cleaned).strip()
    
    # Ensure proper paragraph structure - each paragraph should be substantial
    # Split by double newlines, then rejoin with proper spacing
    paragraphs = cleaned.split('\n\n')
    formatted_paragraphs = []
    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        # Remove excessive internal whitespace
        para = re.sub(r'[ \t]+', ' ', para)
        # Only keep paragraphs with meaningful content (at least 10 chars)
        if len(para) >= 10:
            formatted_paragraphs.append(para)
    
    cleaned = '\n\n'.join(formatted_paragraphs)
    
    return cleaned

_local_summarizer = None
_local_summarizer_lock = threading.Lock()
def local_summary(text, max_length=220):
    if not text:
        return "No text available for summary."
    sentences = _SENT_SPLIT_RE.split(text)
    if sentences and len(sentences) >= 3:
        return " ".join(sentences[:3])[:1000]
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


def safe_local_summary(text, max_length=220):
    fallback = (text[:700] if text else "No text available for summary.")
    return safe_subsystem_call(
        "SUMMARIZATION",
        "local_summary",
        local_summary,
        fallback,
        text,
        max_length=max_length
    )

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
        total = len(self.chunks)
        announce = total > 3  # Only announce progress for longer documents
        current_chunk = self.chunks[self.idx]
        # Headings are already prefixed with "Heading: " in clean_text_simple
        # So they will be read naturally as "Heading: Photosynthesis"
        speak(current_chunk, announce_progress=announce, chunk_num=self.idx, total_chunks=total)
    def next(self):
        if self.idx < len(self.chunks) - 1:
            self.idx += 1
            self.read_current()
        else:
            speak("End of content.")
    def prev(self):
        if self.idx > 0:
            self.idx -= 1
            self.read_current()
        else:
            speak("Beginning of content.")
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

def cache_file_for_text(text_hash: str):
    return os.path.join(CACHE_DIR, f"{text_hash}.json")
def load_from_cache(text_hash: str):
    path = cache_file_for_text(text_hash)
    return load_json(path)
def save_to_cache(text_hash: str, cleaned_text: str, summary: str, raw_text: str, meta=None):
    obj = {"raw_text": raw_text, "cleaned_text": cleaned_text, "summary": summary, "meta": meta or {}}
    path = cache_file_for_text(text_hash)
    save_json(path, obj)

def call_llm_for_json(raw_text: str):
    """Call LLM API to get cleaned text and summary in JSON format."""
    try:
        if not raw_text or not raw_text.strip():
            print("[WARN] Empty text provided to LLM")
            return None, None, "empty_input"
        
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
            print(f"[DEBUG] Calling LLM for JSON (truncated input len={len(payload_text)})")
            with api_lock:
                resp = requests.post(url, headers=headers, json=data, timeout=15)  # Increased timeout slightly
            if resp.status_code != 200:
                print(f"[ERROR] LLM call status {resp.status_code}: {resp.text[:400]}")
                return None, None, f"http_{resp.status_code}"
            
            try:
                j = resp.json()
            except json.JSONDecodeError as e:
                print(f"[ERROR] LLM response is not valid JSON: {e}")
                print(f"[DEBUG] Response text: {resp.text[:500]}")
                return None, None, "json_decode_error"
            
            content = j.get("choices", [{}])[0].get("message", {}).get("content")
            if not content:
                print(f"[ERROR] LLM returned no content. Full response: {j}")
                return None, None, "no_content"
            
            try:
                parsed = json.loads(content.strip())
                cleaned = parsed.get("cleaned_text", "").strip()
                summary = parsed.get("summary", "").strip()
                if not cleaned and not summary:
                    print("[WARN] LLM returned empty cleaned_text and summary")
                return cleaned, summary, "ok"
            except json.JSONDecodeError:
                # Try to extract JSON from response
                m = re.search(r'\{.*\}', content, re.S)
                if m:
                    try:
                        parsed = json.loads(m.group(0))
                        cleaned = parsed.get("cleaned_text", "").strip()
                        summary = parsed.get("summary", "").strip()
                        return cleaned, summary, "ok"
                    except Exception as e:
                        print(f"[ERROR] Failed to parse extracted JSON: {e}")
                
                print(f"[ERROR] LLM returned unparsable content; preview: {content[:400]}")
                return None, None, "parse_error"
        except requests.exceptions.Timeout as e:
            print(f"[WARN] LLM request timeout (network may be slow): {e}")
            print("[INFO] Will use local summarization instead")
            return None, None, "timeout"
        except requests.exceptions.ConnectionError as e:
            print(f"[WARN] Network connection failed (check internet connection): {e}")
            print("[INFO] Will use local summarization instead")
            return None, None, "connection_error"
        except requests.exceptions.RequestException as e:
            print(f"[WARN] LLM request failed: {e}")
            print("[INFO] Will use local summarization instead")
            traceback.print_exc()
            return None, None, "request_exception"
    except Exception as e:
        print(f"[ERROR] Unexpected LLM error: {e}")
        traceback.print_exc()
        return None, None, "unexpected_error"


def safe_call_llm_for_json(raw_text: str):
    result = safe_subsystem_call(
        "LLM_API",
        "call_llm_for_json",
        call_llm_for_json,
        (None, None, "safe_fallback"),
        raw_text
    )
    cleaned, summary, status = result if isinstance(result, tuple) and len(result) == 3 else (None, None, "safe_fallback")
    if status == "ok" and (summary and summary.strip()):
        return cleaned, summary, status
    log("LLM_API", f"LLM unavailable/invalid ({status}); using local summary fallback", status="FAILURE")
    fallback_summary = safe_local_summary(raw_text)
    if not fallback_summary or not fallback_summary.strip():
        fallback_summary = (raw_text[:500] if raw_text else "No summary available.")
    fallback_cleaned = cleaned or raw_text or ""
    return fallback_cleaned, fallback_summary, f"fallback_{status}"

def query_llm_plain(prompt: str, max_tokens=None):
    """Query LLM with a plain text prompt and return the response."""
    try:
        if not prompt or not prompt.strip():
            print("[WARN] Empty prompt provided to LLM")
            return None, "empty_prompt"
        
        api_key = config.get("openrouter_api_key") or os.getenv("OPENROUTER_API_KEY")
        if not api_key:
            print("[WARN] No API key for LLM query")
            return None, "no_api_key"
        
        url = "https://api.openrouter.ai/v1/chat/completions"
        model = config.get("model", "x-ai/grok-4")
        data = {"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": int(max_tokens or config.get("max_tokens", 500))}
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        
        try:
            with api_lock:
                resp = requests.post(url, headers=headers, json=data, timeout=15)
            if resp.status_code != 200:
                print(f"[ERROR] query_llm_plain status {resp.status_code}: {resp.text[:400]}")
                return None, f"http_{resp.status_code}"
            
            try:
                j = resp.json()
            except json.JSONDecodeError as e:
                print(f"[ERROR] LLM response is not valid JSON: {e}")
                return None, "json_decode_error"
            
            content = j.get("choices", [{}])[0].get("message", {}).get("content")
            if not content:
                print(f"[WARN] LLM returned empty content. Response: {j}")
                return None, "no_content"
            
            return content, "ok"
        except requests.exceptions.Timeout as e:
            print(f"[ERROR] LLM query timeout: {e}")
            return None, "timeout"
        except requests.exceptions.RequestException as e:
            print(f"[ERROR] query_llm_plain request failed: {e}")
            traceback.print_exc()
            return None, "request_exception"
    except Exception as e:
        print(f"[ERROR] query_llm_plain failed: {e}")
        traceback.print_exc()
        return None, "error"


def safe_query_llm_plain(prompt: str, max_tokens=None):
    return safe_subsystem_call(
        "LLM_API",
        "query_llm_plain",
        query_llm_plain,
        (None, "safe_fallback"),
        prompt,
        max_tokens=max_tokens
    )


def generate_summary_resilient(txt, current_cleaned="", raw_text=""):
    """
    Deterministic summary generation: LLM first, local fallback guaranteed.
    """
    source = txt or current_cleaned or raw_text or ""
    if not source.strip():
        return current_cleaned or "", "No text available for summary.", "no_input"

    (llm_result, timeout_status) = call_with_timeout(
        20,
        safe_call_llm_for_json,
        (None, None, "timeout"),
        source
    )
    if timeout_status == "timeout":
        log("SUMMARIZATION", "LLM summary timed out; switching to local fallback", status="FAILURE")
        cleaned, summary, status = None, None, "timeout"
    else:
        cleaned, summary, status = llm_result if isinstance(llm_result, tuple) and len(llm_result) == 3 else (None, None, "safe_fallback")

    if not summary or not str(summary).strip():
        summary = safe_local_summary(source)
        status = f"local_{status}"

    if not summary or not str(summary).strip():
        summary = source[:500] if len(source) > 500 else source
        status = f"basic_{status}"

    if not summary or not str(summary).strip():
        summary = "Summary unavailable."

    cleaned_final = cleaned or current_cleaned or source
    return cleaned_final, summary, status

def is_browser_window(hwnd):
    """Detect if window is a browser."""
    try:
        if win32gui:
            class_name = win32gui.GetClassName(hwnd)
            title = win32gui.GetWindowText(hwnd)
            browser_classes = ["Chrome_WidgetWin_1", "MozillaWindowClass", "ApplicationFrameWindow", "IEFrame"]
            browser_keywords = ["chrome", "firefox", "edge", "opera", "brave", "safari", "browser"]
            if any(bc.lower() in class_name.lower() for bc in browser_classes):
                return True
            if any(bk in title.lower() for bk in browser_keywords):
                return True
    except Exception:
        pass
    return False

def scroll_window_down(hwnd, scroll_amount=300):
    """Scroll the active window down by scroll_amount pixels."""
    try:
        # Use pyautogui to scroll
        pyautogui.scroll(-scroll_amount)
        time.sleep(0.3)  # Wait for content to load
        return True
    except Exception as e:
        print(f"[DEBUG] scroll_window_down failed: {e}")
        return False

def scroll_to_top(hwnd):
    """Scroll window back to top."""
    try:
        for _ in range(5):
            pyautogui.scroll(500)
            time.sleep(0.1)
    except Exception:
        pass

def deduplicate_text(texts_list):
    """Remove duplicate content from multiple scroll passes."""
    if not texts_list:
        return ""
    
    # Use OrderedDict to preserve order while removing duplicates
    seen_hashes = set()
    unique_lines = []
    
    for text in texts_list:
        if not text:
            continue
        lines = text.splitlines()
        for line in lines:
            line = line.strip()
            if not line or len(line) < 3:
                continue
            # Create hash of normalized line
            normalized = re.sub(r'\s+', ' ', line.lower())
            line_hash = hashlib.md5(normalized.encode()).hexdigest()
            if line_hash not in seen_hashes:
                seen_hashes.add(line_hash)
                unique_lines.append(line)
    
    # Remove common headers/footers that appear multiple times
    line_counts = {}
    for line in unique_lines:
        normalized = re.sub(r'\s+', ' ', line.lower())
        line_counts[normalized] = line_counts.get(normalized, 0) + 1
    
    # Filter out lines that appear too frequently (likely headers/footers)
    filtered_lines = []
    for line in unique_lines:
        normalized = re.sub(r'\s+', ' ', line.lower())
        if line_counts[normalized] <= 2:  # Allow up to 2 occurrences
            filtered_lines.append(line)
        elif len(line) > 50:  # Keep longer lines even if repeated
            filtered_lines.append(line)
    
    return '\n'.join(filtered_lines)

def extract_text_via_uia(hwnd):
    """Extract text using Windows UIA automation. Defined early to avoid reference errors."""
    global _have_pywinauto
    try:
        if not _have_pywinauto:
            try:
                from pywinauto import Application
                _have_pywinauto = True
            except Exception as e:
                _have_pywinauto = False
                print(f"[WARN] pywinauto not available: {e}")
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
                except Exception as e:
                    print(f"[DEBUG] UIA descendant extraction error: {e}")
                    continue
        except Exception as e:
            print(f"[DEBUG] UIA descendants() failed: {e}")
            try:
                t = dlg.window_text()
                if t:
                    texts.append(t)
            except Exception as e2:
                print(f"[DEBUG] UIA window_text() failed: {e2}")
        joined = "\n".join(texts).strip()
        return joined or None
    except Exception as e:
        print(f"[ERROR] UIA extraction failed: {e}")
        traceback.print_exc()
        return None

def extract_text_with_auto_scroll(hwnd, max_scrolls=15, timeout_seconds=60):
    """Extract text with automatic scrolling for browsers/scrollable documents."""
    try:
        start_time = time.time()
        all_texts = []
        seen_content_hashes = set()
        no_new_content_count = 0
        
        # First capture at top
        extracted = None
        try:
            if hwnd:
                extracted = extract_text_via_uia(hwnd)
                if not extracted:
                    browser_text = extract_text_from_browser_via_dom(hwnd)
                    if browser_text:
                        extracted = browser_text
        except Exception as e:
            print(f"[ERROR] Initial text extraction failed: {e}")
            traceback.print_exc()
        
        if not extracted:
            try:
                img, bbox = safe_capture_active_window_image()
                if img:
                    img_p = safe_preprocess_image_for_ocr(img)
                    extracted = safe_ocr_image_to_text(img_p)
            except Exception as e:
                print(f"[ERROR] OCR extraction failed: {e}")
                traceback.print_exc()
        
        if extracted:
            try:
                cleaned = clean_text_simple(extracted)
                content_hash = hashlib.md5(cleaned.encode()).hexdigest()
                all_texts.append(cleaned)
                seen_content_hashes.add(content_hash)
            except Exception as e:
                print(f"[ERROR] Text cleaning failed: {e}")
                traceback.print_exc()
        
        # Check if this is a browser or scrollable document
        is_browser = False
        try:
            is_browser = is_browser_window(hwnd)
        except Exception as e:
            print(f"[WARN] Browser detection failed: {e}")
        
        if not is_browser and not extracted:
            return extracted  # Not scrollable, return what we have
        
        # Auto-scroll and capture with timeout
        scroll_count = 0
        while scroll_count < max_scrolls:
            # Safety timeout
            if time.time() - start_time > timeout_seconds:
                print(f"[INFO] Auto-scroll timeout after {timeout_seconds} seconds")
                break
            
            try:
                if not scroll_window_down(hwnd, scroll_amount=400):
                    print("[INFO] Scroll failed, stopping auto-scroll")
                    break
            except Exception as e:
                print(f"[ERROR] Scroll operation failed: {e}")
                break
            
            # Capture after scroll
            extracted_scroll = None
            try:
                if hwnd:
                    extracted_scroll = extract_text_via_uia(hwnd)
                    if not extracted_scroll:
                        browser_text = extract_text_from_browser_via_dom(hwnd)
                        if browser_text:
                            extracted_scroll = browser_text
            except Exception as e:
                print(f"[ERROR] Scroll capture failed: {e}")
            
            if not extracted_scroll:
                try:
                    img, bbox = safe_capture_active_window_image()
                    if img:
                        img_p = safe_preprocess_image_for_ocr(img)
                        extracted_scroll = safe_ocr_image_to_text(img_p)
                except Exception as e:
                    print(f"[ERROR] OCR during scroll failed: {e}")
            
            if extracted_scroll:
                try:
                    cleaned_scroll = clean_text_simple(extracted_scroll)
                    content_hash = hashlib.md5(cleaned_scroll.encode()).hexdigest()
                    
                    if content_hash in seen_content_hashes:
                        no_new_content_count += 1
                        if no_new_content_count >= 2:  # No new content for 2 consecutive scrolls
                            print("[INFO] No new content detected, stopping scroll")
                            break
                    else:
                        seen_content_hashes.add(content_hash)
                        all_texts.append(cleaned_scroll)
                        no_new_content_count = 0
                except Exception as e:
                    print(f"[ERROR] Text cleaning during scroll failed: {e}")
            
            scroll_count += 1
        
        # Scroll back to top
        try:
            scroll_to_top(hwnd)
            time.sleep(0.3)
        except Exception as e:
            print(f"[WARN] Failed to scroll to top: {e}")
        
        # Merge and deduplicate
        try:
            if len(all_texts) > 1:
                merged = deduplicate_text(all_texts)
                return merged
            elif all_texts:
                return all_texts[0]
        except Exception as e:
            print(f"[ERROR] Text deduplication failed: {e}")
            traceback.print_exc()
            # Return first text as fallback
            if all_texts:
                return all_texts[0]
        
        return extracted
    except Exception as e:
        print(f"[ERROR] extract_text_with_auto_scroll failed: {e}")
        traceback.print_exc()
        return None

def extract_text_from_browser_via_dom(hwnd):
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

        # For protected hosts, we'll try UIA extraction instead of HTTP fetch
        protected_hosts = ("docs.google.com", "drive.google.com")
        is_protected = False
        if url:
            short = url.lower()
            if any(h in short for h in protected_hosts):
                print("[INFO] Detected protected URL, using UIA extraction instead:", url[:200])
                is_protected = True
                url = None  # Skip HTTP fetch for protected sites

        if url and not is_protected:
            url = url.strip()
            print("[DEBUG] Found URL via UIA:", url[:200])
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
                        text = re.sub(r'<[^>]+>', ' ', html)
                        cleaned = clean_text_simple(text)
                        return cleaned
                else:
                    print("[WARN] fetch failed for URL", resp.status_code)
            except Exception as e:
                print("[WARN] HTTP fetch failed for URL:", e)
        # Always try UIA extraction for document content (works for protected sites too)
        try:
            descendants = dlg.descendants()
            texts = []
            for c in descendants:
                try:
                    ctrl_type = c.element_info.control_type
                    # Include more control types for better text extraction
                    if ctrl_type in ("Document", "Text", "Edit", "StaticText"):
                        txt = c.window_text()
                        if txt and len(txt.strip()) > 5:  # Lower threshold to capture more text
                            texts.append(txt.strip())
                except Exception as e:
                    print(f"[DEBUG] UIA descendant extraction error: {e}")
                    continue
            if texts:
                joined = "\n".join(texts)
                cleaned = clean_text_simple(joined)
                if cleaned and len(cleaned.strip()) > 10:
                    print(f"[INFO] Extracted {len(cleaned)} characters via UIA")
                    return cleaned
        except Exception as e:
            print(f"[DEBUG] UIA descendants extraction failed: {e}")
            # Fallback: try window text directly
            try:
                window_text = dlg.window_text()
                if window_text and len(window_text.strip()) > 10:
                    cleaned = clean_text_simple(window_text)
                    if cleaned:
                        print(f"[INFO] Extracted {len(cleaned)} characters via window text")
                        return cleaned
            except Exception as e2:
                print(f"[DEBUG] Window text extraction failed: {e2}")
    except Exception as e:
        print("[DEBUG] extract_text_from_browser_via_dom failed:", e)
    return None

def get_foreground_hwnd():
    try:
        if win32gui:
            return win32gui.GetForegroundWindow()
    except Exception:
        pass
    return None

def capture_active_window_image():
    """Capture screenshot of the active window."""
    try:
        win = gw.getActiveWindow()
        if not win:
            print("[WARN] No active window found")
            return None, None
        
        try:
            left = max(0, int(win.left))
            top = max(0, int(win.top))
            width = max(1, int(win.width))
            height = max(1, int(win.height))
        except (AttributeError, ValueError, TypeError) as e:
            print(f"[ERROR] Invalid window dimensions: {e}")
            return None, None
        
        bbox = (left, top, left + width, top + height)
        try:
            img = pyautogui.screenshot(region=bbox)
            return img, bbox
        except Exception as e:
            print(f"[ERROR] Screenshot capture failed: {e}")
            traceback.print_exc()
            return None, None
    except Exception as e:
        print(f"[ERROR] capture_active_window_image failed: {e}")
        traceback.print_exc()
        return None, None


def safe_capture_active_window_image():
    return safe_subsystem_call(
        "SCREEN_CAPTURE",
        "capture_active_window_image",
        capture_active_window_image,
        (None, None)
    )

def preprocess_image_for_ocr(img):
    try:
        img = img.convert("L")
        img = ImageEnhance.Contrast(img).enhance(1.8)
        img = img.filter(ImageFilter.SHARPEN)
        return img
    except Exception as e:
        print("[WARN] preprocess_image_for_ocr failed:", e)
        return img


def safe_preprocess_image_for_ocr(img):
    return safe_subsystem_call(
        "OCR",
        "preprocess_image_for_ocr",
        preprocess_image_for_ocr,
        img,
        img
    )

def ocr_image_to_text(img):
    if pytesseract is None:
        return None
    try:
        text = pytesseract.image_to_string(img, lang=config.get("ocr_language", "eng"))
        return text.strip() or None
    except Exception as e:
        print("[ERROR] pytesseract failed:", e)
        return None


def safe_ocr_image_to_text(img):
    return safe_subsystem_call(
        "OCR",
        "ocr_image_to_text",
        ocr_image_to_text,
        None,
        img
    )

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
    """
    Process math equation from image and explain it explicitly for visually impaired students.
    Ensures no discrepancy between what's on screen and what's read.
    """
    try:
        if not path or not os.path.exists(path):
            print(f"[ERROR] Math image path does not exist: {path}")
            speak("Could not find equation image.")
            return
        
        speak("Processing mathematical equation. Please wait.")
        
        try:
            with open(path, "rb") as f:
                b = f.read()
        except Exception as e:
            print(f"[ERROR] Failed to read math image: {e}")
            speak("Could not read equation image.")
            return
        
        try:
            h = hashlib.sha256(b).hexdigest()
        except Exception as e:
            print(f"[ERROR] Failed to hash image: {e}")
            h = None
        
        cached = None
        if h:
            try:
                cached = load_from_cache(h)
            except Exception as e:
                print(f"[WARN] Cache load failed: {e}")
        
        if cached and cached.get("summary"):
            try:
                # Read explanation with step-by-step structure
                explanation = cached["summary"]
                # Break into steps if possible
                sentences = _SENT_SPLIT_RE.split(explanation)
                step_num = 1
                for i, sent in enumerate(sentences):
                    sent = sent.strip()
                    if not sent:
                        continue
                    # Add step markers for first few sentences
                    if i < 3:
                        speak(f"Step {step_num}. {sent}")
                        step_num += 1
                    else:
                        speak(sent)
                return
            except Exception as e:
                print(f"[ERROR] Error reading cached explanation: {e}")
                # Continue to generate new explanation
        
        # Try pix2tex first (best for LaTeX equations)
        latex = None
        err = None
        try:
            latex, err = try_pix2tex_on_image(path)
        except Exception as e:
            print(f"[ERROR] pix2tex processing failed: {e}")
            traceback.print_exc()
        
        if latex:
            try:
                # Enhanced prompt for visually impaired students - explicit and detailed
                prompt = (
                    "You are a patient math teacher explaining an equation to a blind student. "
                    "The student cannot see the equation, so you must be extremely explicit and clear. "
                    "Read the equation aloud exactly as written, then explain each part step-by-step. "
                    "Use phrases like 'the equation reads', 'this means', 'we have' to be clear. "
                    "Preserve all variables, symbols, units, and scientific notation exactly. "
                    "Break down complex expressions into smaller parts. "
                    "Start by reading the entire equation, then explain what it means.\n\n"
                    f"LaTeX equation: {latex}\n\n"
                    "Provide a clear, step-by-step explanation:"
                )
                answer, status = safe_query_llm_plain(prompt, max_tokens=1000)
                if status == "ok" and answer:
                    if h:
                        try:
                            save_to_cache(h, latex, answer, latex, meta={"method": "pix2tex+llm"})
                        except Exception as e:
                            print(f"[WARN] Failed to cache math explanation: {e}")
                    
                    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                    try:
                        math_output_path = os.path.join(OUTPUTS_DIR, f"{timestamp}_math.txt")
                        with open(math_output_path, "w", encoding="utf-8") as f:
                            f.write(f"LaTeX: {latex}\n\nExplanation: {answer}")
                        print(f"[INFO] Saved math explanation to {math_output_path}")
                    except Exception as e:
                        print(f"[WARN] Failed to save math explanation: {e}")
                    
                    # Read equation first, then explanation
                    speak(f"The equation reads: {latex}")
                    time.sleep(0.5)
                    speak("Explanation:")
                    
                    # Break into steps for natural reading
                    try:
                        sentences = _SENT_SPLIT_RE.split(answer)
                        for sent in sentences:
                            sent = sent.strip()
                            if sent:
                                speak(sent)
                    except Exception as e:
                        print(f"[ERROR] Error speaking math explanation: {e}")
                        speak(answer[:500])  # Fallback: speak first 500 chars
                    return
                else:
                    print(f"[WARN] LLM query failed with status: {status}, using fallback")
                    # Fallback: read LaTeX directly
                    speak(f"The equation reads: {latex}")
                    speak("This is a mathematical equation. For detailed explanation, please ensure internet connection.")
                    return
            except Exception as e:
                print(f"[ERROR] Error processing pix2tex result: {e}")
                traceback.print_exc()
                # Fallback: read LaTeX directly
                if latex:
                    speak(f"The equation reads: {latex}")
        
        # Fallback to OCR
        ocr_text = None
        try:
            from PIL import Image as PILImage
            img = PILImage.open(path)
            ocr_text = safe_ocr_image_to_text(img)
        except Exception as e:
            print(f"[ERROR] OCR processing failed: {e}")
            traceback.print_exc()
        
        if not ocr_text:
            print("[WARN] No text detected from OCR")
            speak("No equation detected.")
            return
        
        # Check if OCR text looks like math
        try:
            math_indicators = ['=', '+', '-', '*', '/', '^', '(', ')', '[', ']', '{', '}', 'x', 'y', 'z', '∫', '∑', '√', 'π']
            has_math = any(indicator in ocr_text for indicator in math_indicators)
        except Exception as e:
            print(f"[ERROR] Math detection failed: {e}")
            has_math = False
        
        if has_math:
            try:
                # Enhanced prompt for OCR math - be explicit for visually impaired
                prompt = (
                    "You are a patient math teacher explaining an equation to a blind student. "
                    "The student cannot see the equation, so you must be extremely explicit. "
                    "First, read the equation exactly as written, character by character if needed. "
                    "Then explain what it means step-by-step. "
                    "Use clear phrases like 'the equation shows', 'this means', 'we have'. "
                    "Preserve all variables, symbols, units, and scientific notation exactly. "
                    "Break down complex expressions into smaller parts.\n\n"
                    f"Mathematical expression: {ocr_text}\n\n"
                    "Provide a clear explanation:"
                )
                answer, status = safe_query_llm_plain(prompt, max_tokens=1000)
                if status == "ok" and answer:
                    if h:
                        try:
                            save_to_cache(h, ocr_text, answer, ocr_text, meta={"method": "ocr+llm"})
                        except Exception as e:
                            print(f"[WARN] Failed to cache OCR math explanation: {e}")
                    
                    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                    try:
                        math_output_path = os.path.join(OUTPUTS_DIR, f"{timestamp}_math.txt")
                        with open(math_output_path, "w", encoding="utf-8") as f:
                            f.write(f"OCR Text: {ocr_text}\n\nExplanation: {answer}")
                        print(f"[INFO] Saved math explanation to {math_output_path}")
                    except Exception as e:
                        print(f"[WARN] Failed to save math explanation: {e}")
                    
                    # Read equation first, then explanation
                    speak(f"The equation reads: {ocr_text}")
                    time.sleep(0.5)
                    speak("Explanation:")
                    
                    # Break into steps for natural reading
                    try:
                        sentences = _SENT_SPLIT_RE.split(answer)
                        for sent in sentences:
                            sent = sent.strip()
                            if sent:
                                speak(sent)
                    except Exception as e:
                        print(f"[ERROR] Error speaking OCR math explanation: {e}")
                        speak(answer[:500])  # Fallback: speak first 500 chars
                    return
                else:
                    print(f"[WARN] LLM query for OCR math failed with status: {status}")
                    # Fallback: read OCR text directly
                    speak(f"The equation reads: {ocr_text}")
                    speak("This is a mathematical expression. For detailed explanation, please ensure internet connection.")
                    return
            except Exception as e:
                print(f"[ERROR] Error processing OCR math result: {e}")
                traceback.print_exc()
                # Fallback: read OCR text directly
                speak(f"The equation reads: {ocr_text}")
                return
        
        speak("No mathematical equation detected in the image.")
    except Exception as e:
        print(f"[ERROR] math_flow_from_image failed: {e}")
        traceback.print_exc()
        speak("Could not explain equation.")


def safe_math_flow_from_image(path, context_text=""):
    safe_subsystem_call(
        "MATH_PROCESSING",
        "math_flow_from_image",
        math_flow_from_image,
        None,
        path,
        context_text
    )

def capture_and_process(active_only=True, ask_for_summary_immediately=False):
    """
    Main function to capture and process screen content.
    Now uses Zentora AI pipeline instead of screenshot-based approach.
    """
    global current_doc, _summary_prompted_this_session, zentora_pipeline
    
    if not zentora_pipeline:
        speak("Zentora pipeline not available. Falling back to basic mode.")
        # Fallback: try to use legacy method if absolutely necessary
        # But this should not happen in normal operation
        return
    
    try:
        log("PIPELINE", "capture_and_process started", status="START", state=orchestrator.get_state().value)
        speak("Analyzing screen.")

        # Stage 1: CAPTURE
        orchestrator._set_state(PipelineState.CAPTURING, "capture_and_process.capture")
        is_running = safe_subsystem_call(
            "CAPTURE",
            "zentora_pipeline.is_running",
            zentora_pipeline.is_running,
            False
        )
        if not is_running:
            _, st = call_with_timeout(
                8,
                lambda: safe_subsystem_call(
                    "CAPTURE",
                    "zentora_pipeline.start",
                    zentora_pipeline.start,
                    None
                ),
                None
            )
            if st != "ok":
                log("CAPTURE", f"Pipeline start timeout/error: {st}", status="FAILURE", state=orchestrator.get_state().value)
            time.sleep(0.5)  # Give it time to acquire initial state

        # Stage 2: PROCESSING
        orchestrator._set_state(PipelineState.PROCESSING, "capture_and_process.process")
        (explanation, explain_status) = call_with_timeout(
            20,
            lambda: safe_subsystem_call(
                "CAPTURE",
                "zentora_pipeline.execute_command",
                zentora_pipeline.execute_command,
                None,
                "explain this screen"
            ),
            None
        )
        if explain_status != "ok":
            log("CAPTURE", f"Explain command timeout/error: {explain_status}", status="FAILURE", state=orchestrator.get_state().value)
            explanation = None

        # Stage 3: SUMMARIZING (if requested)
        if ask_for_summary_immediately and explanation:
            orchestrator._set_state(PipelineState.PROCESSING, "capture_and_process.summarize")
            _, explanation, _ = generate_summary_resilient(explanation, explanation, explanation)

        # Stage 4: SPEAKING
        orchestrator._set_state(PipelineState.SPEAKING, "capture_and_process.speak")
        if explanation:
            log("PIPELINE", "capture_and_process speaking output", status="SUCCESS", state=orchestrator.get_state().value)
            speak(explanation)
        else:
            # Graceful fallback if capture/processing failed.
            fallback = safe_subsystem_call(
                "CAPTURE",
                "zentora_pipeline.execute_command",
                zentora_pipeline.execute_command,
                "",
                "what changed?"
            )
            speak(fallback if fallback else "Could not analyze screen.")

        log("PIPELINE", "capture_and_process completed", status="SUCCESS", state=orchestrator.get_state().value)
    except Exception as e:
        log("PIPELINE", f"capture_and_process failed: {e}", status="FAILURE", state=PipelineState.ERROR.value)
        traceback.print_exc()
        speak("Could not read screen.")


def on_key_press(key):
    """Handle keyboard hotkey presses."""
    global last_key_time, current_doc
    try:
        # Allow turning hotkeys off (e.g. while in a modal dialog)
        if not hotkeys_enabled:
            return

        now = time.time()
        if now - last_key_time < debounce_interval:
            return
        last_key_time = now
        
        try:
            char = getattr(key, "char", None)
        except Exception as e:
            print(f"[WARN] Failed to get key character: {e}")
            return
        
        if not char:
            return
        
        try:
            hk = config.get("hotkeys", {})
        except Exception as e:
            print(f"[ERROR] Failed to get hotkeys config: {e}")
            return

        # Block starting new operations while one is already active.
        # Pause/Resume is allowed so user can stop or continue speech immediately.
        pause_key = hk.get("pause", " ")
        if char != pause_key and orchestrator.get_state() != PipelineState.IDLE:
            print(
                f"[ORCHESTRATOR] Ignoring hotkey '{char}' while state is "
                f"{orchestrator.get_state().value} (active={orchestrator._active_task})."
            )
            return
        
        # Handle different hotkey presses
        try:
            if char == hk.get("read_screen", "r"):
                try:
                    # Use Zentora pipeline to explain screen
                    if zentora_pipeline:
                        execute_controlled(
                            "read_screen",
                            capture_and_process,
                            target_state=PipelineState.CAPTURING,
                            threaded=True
                        )
                    else:
                        speak("Zentora pipeline not available.")
                except Exception as e:
                    print(f"[ERROR] Failed to start capture thread: {e}")
                    speak("Could not start reading.")
            elif char == hk.get("next", "n"):
                try:
                    def _next_action():
                        with reader_lock:
                            if current_doc:
                                current_doc.next()
                            else:
                                speak("No content loaded.")
                    orchestrator.run(
                        "next_chunk",
                        _next_action,
                        target_state=PipelineState.SPEAKING
                    )
                except Exception as e:
                    print(f"[ERROR] Next chunk failed: {e}")
                    traceback.print_exc()
                    speak("Error navigating.")
            elif char == hk.get("previous", "p"):
                try:
                    def _prev_action():
                        with reader_lock:
                            if current_doc:
                                current_doc.prev()
                            else:
                                speak("No content loaded.")
                    orchestrator.run(
                        "previous_chunk",
                        _prev_action,
                        target_state=PipelineState.SPEAKING
                    )
                except Exception as e:
                    print(f"[ERROR] Previous chunk failed: {e}")
                    traceback.print_exc()
                    speak("Error navigating.")
            elif char == hk.get("toggle_summary", "s"):
                try:
                    with reader_lock:
                        if current_doc:
                            if not current_doc.summary:
                                speak("Generating summary.")
                                def _comp():
                                    try:
                                        txt = current_doc.cleaned_text or current_doc.raw_text
                                        if not txt:
                                            speak("No text available for summary.")
                                            return
                                        
                                        text_hash = None
                                        try:
                                            text_hash = sha256_text(txt)
                                        except Exception as e:
                                            print(f"[ERROR] Hash calculation failed: {e}")
                                        
                                        # Deterministic summary generation with guaranteed fallback.
                                        cleaned, summary, status = generate_summary_resilient(
                                            txt,
                                            current_doc.cleaned_text,
                                            current_doc.raw_text
                                        )
                                        
                                        # Update cleaned text if LLM provided better version
                                        if cleaned and cleaned != txt:
                                            current_doc.cleaned_text = cleaned
                                        
                                        # Cache results
                                        if text_hash and config.get("cache_enabled", True):
                                            try:
                                                save_to_cache(text_hash, cleaned, summary, current_doc.raw_text, meta={"llm_status": status})
                                            except Exception as e:
                                                print(f"[WARN] Failed to cache summary: {e}")
                                        
                                        # Save to output files
                                        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                                        try:
                                            with open(os.path.join(OUTPUTS_DIR, f"{timestamp}_cleaned.txt"), "w", encoding="utf-8") as f:
                                                f.write(cleaned)
                                            with open(os.path.join(OUTPUTS_DIR, f"{timestamp}_summary.txt"), "w", encoding="utf-8") as f:
                                                f.write(summary)
                                        except Exception as e:
                                            print(f"[WARN] Failed to save summary files: {e}")
                                        
                                        with reader_lock:
                                            try:
                                                current_doc.set_summary(summary)
                                                current_doc.mode = "summary"
                                                current_doc.update_chunks()
                                                if status != "ok":
                                                    speak("Summary generated locally. Reading summary now.")
                                                else:
                                                    speak("Summary ready. Reading summary now.")
                                                # Always read the summary aloud
                                                current_doc.read_current()
                                            except Exception as e:
                                                print(f"[ERROR] Error updating document with summary: {e}")
                                                traceback.print_exc()
                                                # Fallback: read summary directly
                                                try:
                                                    speak("Summary: " + summary[:500])
                                                except Exception as e2:
                                                    print(f"[ERROR] Failed to speak summary: {e2}")
                                    except Exception as e:
                                        print(f"[ERROR] Summary generation failed: {e}")
                                        traceback.print_exc()
                                        speak("Could not generate summary.")
                                ok = execute_controlled(
                                    "toggle_summary_generate",
                                    _comp,
                                    target_state=PipelineState.PROCESSING,
                                    threaded=True
                                )
                                if not ok:
                                    speak("Another task is running. Please wait.")
                            else:
                                # Toggle between summary and full text - instant, no LLM calls
                                try:
                                    orchestrator.run(
                                        "toggle_summary_read_mode",
                                        lambda: (
                                            current_doc.toggle_mode(),
                                            speak("Reading summary.") if current_doc.mode == "summary" else speak("Reading full text."),
                                            current_doc.read_current()
                                        ),
                                        target_state=PipelineState.SPEAKING
                                    )
                                except Exception as e:
                                    print(f"[ERROR] Toggle mode failed: {e}")
                                    traceback.print_exc()
                                    speak("Error toggling mode.")
                        else:
                            speak("No content loaded.")
                except Exception as e:
                    print(f"[ERROR] Toggle summary handler failed: {e}")
                    traceback.print_exc()
            elif char == hk.get("what_changed", "c"):
                # Ask Zentora pipeline to explain recent changes on screen
                try:
                    if zentora_pipeline:
                        def _what_changed():
                            try:
                                print("[INFO] Hotkey C pressed – describing what changed")
                                explanation = safe_subsystem_call(
                                    "CAPTURE",
                                    "zentora_pipeline.execute_command",
                                    zentora_pipeline.execute_command,
                                    None,
                                    "what changed?"
                                )
                                if explanation:
                                    print(f"[INFO] Changes explanation: {explanation}")
                                    speak(explanation)
                                else:
                                    speak("No changes detected.")
                            except Exception as e:
                                print(f"[ERROR] What-changed command failed: {e}")
                                traceback.print_exc()
                                speak("Could not detect changes.")
                        ok = execute_controlled(
                            "what_changed",
                            _what_changed,
                            target_state=PipelineState.CAPTURING,
                            threaded=True
                        )
                        if not ok:
                            speak("Another task is running. Please wait.")
                    else:
                        speak("Zentora pipeline not available.")
                except Exception as e:
                    print(f"[ERROR] What-changed handler failed: {e}")
                    traceback.print_exc()
            elif char == hk.get("pause", " "):
                try:
                    global engine
                    def _pause_resume_action():
                        if paused_event.is_set():
                            # Pause TTS
                            paused_event.clear()
                            with tts_lock:
                                try:
                                    if engine:
                                        engine.stop()
                                        print("[INFO] TTS paused")
                                except Exception as e:
                                    print(f"[WARN] Failed to stop TTS engine: {e}")
                            speak("Paused.")
                        else:
                            # Resume TTS
                            paused_event.set()
                            speak("Resuming.")
                            with reader_lock:
                                if current_doc:
                                    current_doc.read_current()
                    orchestrator.run(
                        "pause_resume",
                        _pause_resume_action,
                        target_state=PipelineState.SPEAKING
                    )
                except Exception as e:
                    print(f"[ERROR] Pause/resume failed: {e}")
                    traceback.print_exc()
            elif char == hk.get("stop_and_summarize", "t"):
                try:
                    def _stop_and_summarize_action():
                        # Stop current reading and generate summary
                        # Pause TTS first
                        paused_event.clear()
                        with tts_lock:
                            try:
                                engine.stop()
                            except Exception as e:
                                print(f"[WARN] Failed to stop TTS engine: {e}")
                        
                        # Clear the speech queue
                        try:
                            with speech_queue_lock:
                                while not speech_queue.empty():
                                    try:
                                        speech_queue.get_nowait()
                                        speech_queue.task_done()
                                    except queue.Empty:
                                        break
                        except Exception as e:
                            print(f"[WARN] Error clearing speech queue: {e}")
                        
                        # Resume TTS for the summary
                        paused_event.set()
                        
                        with reader_lock:
                            if not current_doc:
                                speak("No content loaded.")
                                return
                            
                            speak("Generating summary.")
                            
                            def _generate_summary_now():
                                try:
                                    txt = current_doc.cleaned_text or current_doc.raw_text
                                    if not txt:
                                        speak("No text available for summary.")
                                        return
                                    
                                    text_hash = None
                                    try:
                                        text_hash = sha256_text(txt)
                                    except Exception as e:
                                        print(f"[ERROR] Hash calculation failed: {e}")
                                    
                                    # Check cache first
                                    cached = None
                                    if text_hash:
                                        try:
                                            cached = load_from_cache(text_hash)
                                        except Exception as e:
                                            print(f"[WARN] Cache load failed: {e}")
                                    
                                    if cached and cached.get("summary"):
                                        try:
                                            summary = cached.get("summary")
                                            with reader_lock:
                                                current_doc.set_summary(summary)
                                                current_doc.mode = "summary"
                                                current_doc.update_chunks()
                                            speak("Summary ready.")
                                            current_doc.read_current()
                                            return
                                        except Exception as e:
                                            print(f"[ERROR] Error loading cached summary: {e}")
                                            # Continue to generate new summary
                                    
                                    # Deterministic summary generation with guaranteed fallback.
                                    cleaned, summary, status = generate_summary_resilient(
                                        txt,
                                        current_doc.cleaned_text,
                                        current_doc.raw_text
                                    )
                                    
                                    # Update cleaned text if LLM provided better version
                                    if cleaned and cleaned != txt:
                                        current_doc.cleaned_text = cleaned
                                    
                                    # Cache results
                                    if text_hash and config.get("cache_enabled", True):
                                        try:
                                            save_to_cache(text_hash, cleaned, summary, current_doc.raw_text, meta={"llm_status": status})
                                        except Exception as e:
                                            print(f"[WARN] Failed to cache summary: {e}")
                                    
                                    # Save to output files
                                    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                                    try:
                                        with open(os.path.join(OUTPUTS_DIR, f"{timestamp}_cleaned.txt"), "w", encoding="utf-8") as f:
                                            f.write(cleaned)
                                        with open(os.path.join(OUTPUTS_DIR, f"{timestamp}_summary.txt"), "w", encoding="utf-8") as f:
                                            f.write(summary)
                                    except Exception as e:
                                        print(f"[WARN] Failed to save summary files: {e}")
                                    
                                    with reader_lock:
                                        try:
                                            current_doc.set_summary(summary)
                                            current_doc.mode = "summary"
                                            current_doc.update_chunks()
                                            if status != "ok":
                                                speak("Summary generated locally. Reading summary now.")
                                            else:
                                                speak("Summary ready. Reading summary now.")
                                            # Always read the summary aloud
                                            current_doc.read_current()
                                        except Exception as e:
                                            print(f"[ERROR] Error updating document with summary: {e}")
                                            traceback.print_exc()
                                            # Fallback: read summary directly
                                            try:
                                                speak("Summary: " + summary[:500])
                                            except Exception as e2:
                                                print(f"[ERROR] Failed to speak summary: {e2}")
                                except Exception as e:
                                    print(f"[ERROR] Summary generation failed: {e}")
                                    traceback.print_exc()
                                    speak("Could not generate summary.")
                            _generate_summary_now()

                    ok = execute_controlled(
                        "stop_and_summarize",
                        _stop_and_summarize_action,
                        target_state=PipelineState.PROCESSING,
                        threaded=True
                    )
                    if not ok:
                        speak("Another task is running. Please wait.")
                except Exception as e:
                    print(f"[ERROR] Stop and summarize handler failed: {e}")
                    traceback.print_exc()
            elif char == hk.get("follow_up", "q"):
                try:
                    with reader_lock:
                        if not current_doc:
                            speak("No content loaded.")
                            return
                        speak("Ask your question.")
                    
                    def _ask():
                        try:
                            q = input("Your question: ").strip()
                            if not q:
                                return
                            
                            # Use summary if available, otherwise cleaned text, fallback to raw
                            ctx = None
                            with reader_lock:
                                if current_doc:
                                    ctx = current_doc.summary if current_doc.summary else (current_doc.cleaned_text or current_doc.raw_text)
                            
                            if not ctx:
                                speak("No content available to answer question.")
                                return
                            
                            # Limit context length to prevent API errors
                            try:
                                max_context = config.get("max_input_chars", 8000) - len(q) - 200
                                if len(ctx) > max_context:
                                    ctx = ctx[:max_context] + "..."
                            except Exception as e:
                                print(f"[WARN] Context truncation failed: {e}")
                            
                            prompt = f"You are an accessibility assistant helping a blind student understand content. Answer the question based on the context below. Be direct and concise. No fluff.\n\nContext:\n{ctx}\n\nQuestion: {q}\n\nAnswer:"
                            answer, status = safe_query_llm_plain(prompt, max_tokens=500)
                            if status != "ok" or not answer:
                                # Fallback to local heuristic
                                speak("Answer may be incomplete.")
                                try:
                                    # Simple keyword matching fallback
                                    q_lower = q.lower()
                                    ctx_lower = ctx.lower()
                                    if any(word in ctx_lower for word in q_lower.split()):
                                        relevant = [s for s in ctx.split('.') if any(word in s.lower() for word in q_lower.split())]
                                        if relevant:
                                            speak(". ".join(relevant[:3]))
                                        else:
                                            speak("The answer may be in the content.")
                                    else:
                                        speak("Could not find answer in content.")
                                except Exception as e:
                                    print(f"[ERROR] Fallback answer generation failed: {e}")
                                    speak("Could not generate answer.")
                            else:
                                speak(answer)
                        except EOFError:
                            print("[INFO] Input stream closed")
                        except Exception as e:
                            print(f"[ERROR] follow_up _ask failed: {e}")
                            traceback.print_exc()
                            speak("Could not answer question.")
                    
                    ok = execute_controlled(
                        "follow_up_question",
                        _ask,
                        target_state=PipelineState.PROCESSING,
                        threaded=True
                    )
                    if not ok:
                        speak("Another task is running. Please wait.")
                except Exception as e:
                    print(f"[ERROR] Follow-up handler failed: {e}")
                    traceback.print_exc()
            elif char == hk.get("math", "x"):
                try:
                    img, bbox = safe_capture_active_window_image()
                    if not img:
                        speak("Could not read screen.")
                        return
                    tmpfn = os.path.join(CACHE_DIR, f"math_{int(time.time())}.png")
                    try:
                        img.save(tmpfn)
                    except Exception as e:
                        print(f"[ERROR] Failed to save math image: {e}")
                        speak("Could not save equation image.")
                        return
                    
                    context_text = ""
                    with reader_lock:
                        if current_doc:
                            context_text = current_doc.cleaned_text or ""
                    
                    def _math_action():
                        safe_math_flow_from_image(tmpfn, context_text)
                    ok = execute_controlled(
                        "math_processing",
                        _math_action,
                        target_state=PipelineState.PROCESSING,
                        threaded=True
                    )
                    if not ok:
                        speak("Another task is running. Please wait.")
                except Exception as e:
                    print(f"[ERROR] Math handler failed: {e}")
                    traceback.print_exc()
                    speak("Could not process equation.")
            elif char == hk.get("settings", "m"):
                def settings_cli():
                    try:
                        speak("Opening settings.")
                        print("\n--- SETTINGS ---")
                        print("1) Show current config")
                        print("2) Toggle default output (summary/raw)")
                        print("3) Toggle cache enabled")
                        print("0) Exit")
                        try:
                            choice = input("Choice: ").strip()
                        except (EOFError, KeyboardInterrupt):
                            choice = "0"
                        except Exception as e:
                            print(f"[WARN] Input error: {e}")
                            choice = "0"
                        
                        if choice == "1":
                            try:
                                print(json.dumps(config_for_storage(config), indent=2))
                            except Exception as e:
                                print(f"[ERROR] Failed to print config: {e}")
                        elif choice == "2":
                            try:
                                config["default_output"] = "raw" if config.get("default_output") == "summary" else "summary"
                                print("default_output set to", config["default_output"])
                            except Exception as e:
                                print(f"[ERROR] Failed to toggle output: {e}")
                        elif choice == "3":
                            try:
                                config["cache_enabled"] = not config.get("cache_enabled", True)
                                print("cache_enabled:", config["cache_enabled"])
                            except Exception as e:
                                print(f"[ERROR] Failed to toggle cache: {e}")
                        
                        speak("Exiting settings.")
                        try:
                            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                                json.dump(config_for_storage(config), f, indent=2)
                            print(f"[INFO] Config saved to {CONFIG_FILE}")
                        except Exception as e:
                            print(f"[WARN] Could not save config: {e}")
                    except Exception as e:
                        print(f"[ERROR] Settings CLI failed: {e}")
                        traceback.print_exc()
                
                ok = execute_controlled(
                    "settings_cli",
                    settings_cli,
                    target_state=PipelineState.PROCESSING,
                    threaded=True
                )
                if not ok:
                    speak("Another task is running. Please wait.")
        except Exception as e:
            print(f"[ERROR] Hotkey handler error: {e}")
            traceback.print_exc()
    except Exception as e:
        print(f"[ERROR] Keyboard handler error: {e}")
        traceback.print_exc()

def start_listeners():
    listener = keyboard.Listener(on_press=on_key_press)
    listener.start()
    return listener

def show_login_screen():
    """
    Show login screen before starting main application.
    
    PLACEHOLDER NOTE: If you want to skip login or customize authentication,
    modify this function or set SKIP_LOGIN environment variable.
    """
    try:
        # Check for skip login flag
        if os.environ.get("SKIP_LOGIN", "").lower() in ("1", "true", "yes"):
            print("[INFO] Skipping login (SKIP_LOGIN environment variable set)")
            return True
        
        import tkinter as tk
        from tkinter import messagebox
        import sys
        
        # Check if login.py exists and can be imported
        login_module_path = os.path.join(BASE_DIR, "login.py")
        if os.path.exists(login_module_path):
            try:
                # Import login module
                sys.path.insert(0, BASE_DIR)
                import login
                
                # Create and run login screen.
                # Pass start_main_app=False so that login does not
                # try to import and start reader3 again – control
                # returns here instead and main() continues setup.
                root = tk.Tk()
                login_app = login.LoginScreen(root, start_main_app=False)
                root.mainloop()
                return True
            except ImportError as e:
                print(f"[WARN] Could not import login module: {e}")
                print("[INFO] Starting without login screen")
                return False
            except Exception as e:
                print(f"[WARN] Login screen error: {e}")
                print("[INFO] Starting without login screen")
                return False
        else:
            print("[INFO] login.py not found, starting without login screen")
            return False
    except ImportError:
        print("[INFO] tkinter not available, starting without login screen")
        return False
    except Exception as e:
        print(f"[WARN] Login screen initialization failed: {e}")
        print("[INFO] Starting without login screen")
        return False

def main():
    """Main entry point for the accessibility reader."""
    print("[INFO] Accessibility reader starting.")
    
    # Show login screen first
    try:
        login_shown = show_login_screen()
        if login_shown:
            print("[INFO] Login completed, starting reader application")
    except Exception as e:
        print(f"[WARN] Login screen error: {e}")
        print("[INFO] Continuing without login...")
    
    # Start Zentora pipeline
    global zentora_pipeline
    if zentora_pipeline:
        try:
            zentora_pipeline.start()
            print("[INFO] Zentora AI pipeline started")
        except Exception as e:
            print(f"[ERROR] Failed to start Zentora pipeline: {e}")
            traceback.print_exc()
    
    print("[INFO] Hotkeys: R=Explain Screen, C=What Changed, N=Next, P=Previous, S=Summary, Space=Pause/Resume, T=Stop & Summarize, Q=Question, X=Math, M=Settings")
    print("[INFO] Zentora AI: Continuous semantic accessibility layer active")
    
    # Lightweight TTS sanity check using the shared engine and worker.
    # We avoid creating a second pyttsx3 engine or calling runAndWait() here,
    # because the worker thread already owns the event loop.
    print("[INFO] Testing TTS system (queue-based)...")
    global engine
    try:
        if engine is None:
            print("[WARN] TTS engine is None - attempting to initialize")
            engine = pyttsx3.init()
            engine.setProperty("rate", 150)
            engine.setProperty("volume", 0.9)
        # Use the standard speak() pipeline so this behaves exactly like
        # the rest of the application.
        speak("Reader ready. Press R to explain this screen, or C to ask what changed.")
        time.sleep(0.5)
        queue_size = speech_queue.qsize()
        print(f"[INFO] Speech queue size after test enqueue: {queue_size}")
    except Exception as e:
        print(f"[ERROR] TTS sanity check failed: {e}")
        traceback.print_exc()
        # Do NOT claim that TTS is completely unavailable; the worker may still
        # be able to speak. We simply log the error for debugging.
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
        # Stop Zentora pipeline
        if zentora_pipeline:
            try:
                zentora_pipeline.stop()
            except Exception as e:
                print(f"[WARN] Error stopping Zentora pipeline: {e}")
        speech_queue.put(None)
        tts_thread.join(timeout=5)
        print("[INFO] Exited cleanly.")

if __name__ == "__main__":
    main()
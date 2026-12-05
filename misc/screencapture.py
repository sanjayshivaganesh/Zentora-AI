import uiautomation as auto
from transformers import pipeline
import pyttsx3


# Load summarizer model (first time will download ~400MB)
summarizer = pipeline("summarization", model="facebook/bart-large-cnn")
say = pyttsx3.init()
def get_active_window_text():
    """Extract text content from the currently focused window using Windows UI Automation"""
    window = auto.GetForegroundControl()
    print(f"[INFO] Active window: {window.Name}")

    texts = []

    # Walk through UI tree, collect only text-like elements
    for control, depth in auto.WalkTree(window, getFirstChild=True, getNextSibling=True):
        if control.ControlTypeName in ["Text", "Edit", "Document"]:
            if control.Name and len(control.Name.strip()) > 0:
                texts.append(control.Name)

    return "\n".join(texts)

def summarize_text(text):
    """Summarize text using Hugging Face transformers"""
    if not text.strip():
        return "No readable text found."

    # BART/LONGFORMER etc work best with chunks
    max_chunk = 500
    chunks = [text[i:i+max_chunk] for i in range(0, len(text), max_chunk)]

    summaries = []
    for chunk in chunks:
        try:
            out = summarizer(chunk, max_length=120, min_length=30, do_sample=False)
            summaries.append(out[0]['summary_text'])
        except Exception as e:
            summaries.append("[Error summarizing chunk] " + str(e))

    return " ".join(summaries)

engine = pyttsx3.init()
engine.setProperty("rate", 180)   # speaking speed (words per minute)
engine.setProperty("volume", 1.0) # 0.0 to 1.0

def speak_text(text):
    """Convert text to speech"""
    if not text.strip():
        return
    engine.say(text)
    engine.runAndWait()

while True:
    say.say("Press control+shift+q to capture the active window's text...")
    say.runAndWait()
    
    text = get_active_window_text()
    print("[INFO] Extracted Text:\n", text)

    summary = summarize_text(text)
    print("[INFO] Summary:\n", summary)

    speak_text(summary)


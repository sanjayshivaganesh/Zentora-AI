import pyttsx3
import PyPDF2
import pytesseract

tts = pyttsx3.init()
tts.setProperty("rate", 180)   
tts.setProperty("volume", 1.0)
def speak_text(text):
    tts.say(text)
    tts.runAndWait()

def extract_pdf():
    text = ""
    with open("TOK Commentary.pdf", "rb") as file:
        reader = PyPDF2.PdfReader(file)
        for page in reader.pages:
            text += page.extract_text() or ""
    return text
    
print(extract_pdf())
speak_text(extract_pdf())

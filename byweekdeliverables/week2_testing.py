import PyPDF2
import pytesseract
from PIL import Image
import pyttsx3
import re
from transformers import pipeline

def extract_text_from_pdf(pdf_path):
    text = ""
    with open(pdf_path, "rb") as file:
        reader = PyPDF2.PdfReader(file)
        for page in reader.pages:
            text += page.extract_text() or ""
    return text

def clean_text(text):
    cleaned = re.sub(r"\s+", " ", text)
    return cleaned.strip()

def summarize(text):
    summarizer = pipeline("summarization", model="sshleifer/distilbart-cnn-12-6")
    summary = summarizer(text, max_length=250, min_length=30, do_sample=False)
    return summary[0]['summary_text']

print("PDF text extraction complete.")
print("Extracted Text:", clean_text(extract_text_from_pdf("TOK Commentary.pdf")))
print(summarize(clean_text(extract_text_from_pdf("TOK Commentary.pdf"))))

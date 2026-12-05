import keyboard
import pyttsx3
import threading

tts = pyttsx3.init()

def speak_text():
    tts.say("Hello! This is a test.")
    tts.runAndWait()

def on_hotkey():
    
    threading.Thread(target=speak_text).start()


keyboard.add_hotkey("ctrl+alt+r", on_hotkey)

print("Press Ctrl+Alt+R to speak. Press Q to quit.")

keyboard.wait("q")
print("Exiting...")

"""
Login Screen for Vision Tool Accessibility Reader

A modern, accessible login interface that can be used as an entry point
to the vision tool application.
"""

import tkinter as tk
from tkinter import ttk, messagebox
import json
import os
import hashlib
import threading

# Try to import pyttsx3 for accessibility feedback
try:
    import pyttsx3
    TTS_AVAILABLE = True
except ImportError:
    TTS_AVAILABLE = False

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
USERS_FILE = os.path.join(BASE_DIR, "users.json")

# Initialize TTS engine if available
tts_engine = None
if TTS_AVAILABLE:
    try:
        tts_engine = pyttsx3.init()
        tts_engine.setProperty("rate", 150)
        tts_engine.setProperty("volume", 0.9)
    except Exception:
        tts_engine = None

def speak(text):
    """Speak text for accessibility."""
    if tts_engine:
        try:
            tts_engine.say(text)
            tts_engine.runAndWait()
        except Exception:
            pass

def hash_password(password):
    """Hash password using SHA256."""
    return hashlib.sha256(password.encode()).hexdigest()

def load_users():
    """Load users from JSON file."""
    if os.path.exists(USERS_FILE):
        try:
            with open(USERS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_users(users):
    """Save users to JSON file."""
    try:
        with open(USERS_FILE, "w", encoding="utf-8") as f:
            json.dump(users, f, indent=2)
        return True
    except Exception:
        return False

def create_default_admin():
    """Create default admin user if no users exist."""
    users = load_users()
    if not users:
        users["admin"] = {
            "password_hash": hash_password("admin123"),
            "role": "admin",
            "created": "2024-01-01"
        }
        save_users(users)
        return True
    return False

def has_users():
    """Check if any users exist."""
    users = load_users()
    return len(users) > 0

class LoginScreen:
    def __init__(self, root, start_main_app: bool = True):
        self.root = root
        # When embedded inside reader3, we don't want login to
        # import and start reader3 again. This flag controls that.
        self.start_main_app = start_main_app
        self.root.title("Vision Tool - Login")
        self.root.geometry("450x550")
        self.root.resizable(False, False)
        
        # Center window on screen
        self.center_window()
        
        # Configure style
        self.setup_style()
        
        # Check if users exist
        self.users_exist = has_users()
        
        # Create default admin if needed (but don't force login)
        if not self.users_exist:
            create_default_admin()
            self.users_exist = True
        
        # Build UI
        self.create_widgets()
        
        # Bind Enter key to login *only* when focus is on password field.
        # This avoids surprising behavior while users are still filling in username.
        self.password_entry.bind('<Return>', lambda e: self.login())
        
        # Focus on username field
        if hasattr(self, 'username_entry'):
            self.username_entry.focus()
        
        # Speak welcome message with explicit guidance about all controls.
        welcome_msg = (
            "Welcome to Vision Tool. "
            "First type your username, then your password. "
            "You can press the green Continue without Login button to skip login, "
            "or press the blue Login button after entering your credentials. "
            "To create an account, activate the Register link below the Login button."
        )
        threading.Thread(target=lambda: speak(welcome_msg), daemon=True).start()
    
    def center_window(self):
        """Center the window on the screen."""
        self.root.update_idletasks()
        width = self.root.winfo_width()
        height = self.root.winfo_height()
        x = (self.root.winfo_screenwidth() // 2) - (width // 2)
        y = (self.root.winfo_screenheight() // 2) - (height // 2)
        self.root.geometry(f'{width}x{height}+{x}+{y}')
    
    def setup_style(self):
        """Configure modern styling."""
        style = ttk.Style()
        style.theme_use('clam')
        
        # Configure colors
        self.bg_color = "#f0f0f0"
        self.accent_color = "#4a90e2"
        self.accent_hover = "#357abd"
        self.text_color = "#333333"
        
        self.root.configure(bg=self.bg_color)
    
    def create_widgets(self):
        """Create all UI widgets."""
        # Main container
        main_frame = tk.Frame(self.root, bg=self.bg_color, padx=40, pady=40)
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Title
        title_label = tk.Label(
            main_frame,
            text="Vision Tool",
            font=("Segoe UI", 28, "bold"),
            bg=self.bg_color,
            fg=self.accent_color
        )
        title_label.pack(pady=(0, 10))
        
        # Subtitle
        subtitle_label = tk.Label(
            main_frame,
            text="Accessibility Reader",
            font=("Segoe UI", 12),
            bg=self.bg_color,
            fg=self.text_color
        )
        subtitle_label.pack(pady=(0, 40))
        
        # Username frame
        username_frame = tk.Frame(main_frame, bg=self.bg_color)
        username_frame.pack(fill=tk.X, pady=(0, 20))
        
        username_label = tk.Label(
            username_frame,
            text="Username",
            font=("Segoe UI", 10),
            bg=self.bg_color,
            fg=self.text_color,
            anchor="w"
        )
        username_label.pack(fill=tk.X, pady=(0, 5))
        
        self.username_entry = tk.Entry(
            username_frame,
            font=("Segoe UI", 11),
            relief=tk.FLAT,
            bd=0,
            highlightthickness=1,
            highlightbackground="#cccccc",
            highlightcolor=self.accent_color,
            bg="white",
            fg=self.text_color,
            insertbackground=self.accent_color
        )
        self.username_entry.pack(fill=tk.X, ipady=10)
        
        # Password frame
        password_frame = tk.Frame(main_frame, bg=self.bg_color)
        password_frame.pack(fill=tk.X, pady=(0, 30))
        
        password_label = tk.Label(
            password_frame,
            text="Password",
            font=("Segoe UI", 10),
            bg=self.bg_color,
            fg=self.text_color,
            anchor="w"
        )
        password_label.pack(fill=tk.X, pady=(0, 5))
        
        self.password_entry = tk.Entry(
            password_frame,
            font=("Segoe UI", 11),
            show="•",
            relief=tk.FLAT,
            bd=0,
            highlightthickness=1,
            highlightbackground="#cccccc",
            highlightcolor=self.accent_color,
            bg="white",
            fg=self.text_color,
            insertbackground=self.accent_color
        )
        self.password_entry.pack(fill=tk.X, ipady=10)
        
        # Continue without login button (primary action)
        self.continue_button = tk.Button(
            main_frame,
            text="Continue without Login",
            font=("Segoe UI", 11, "bold"),
            bg="#27ae60",  # Green color
            fg="white",
            activebackground="#229954",
            activeforeground="white",
            relief=tk.FLAT,
            cursor="hand2",
            padx=20,
            pady=12,
            command=self.continue_without_login
        )
        self.continue_button.pack(fill=tk.X, pady=(0, 10))
        
        # Bind hover effects
        self.continue_button.bind("<Enter>", lambda e: self.continue_button.config(bg="#229954"))
        self.continue_button.bind("<Leave>", lambda e: self.continue_button.config(bg="#27ae60"))
        
        # Divider
        divider_frame = tk.Frame(main_frame, bg=self.bg_color)
        divider_frame.pack(fill=tk.X, pady=(10, 10))
        
        divider_line = tk.Frame(divider_frame, bg="#cccccc", height=1)
        divider_line.pack(fill=tk.X)
        
        divider_label = tk.Label(
            divider_frame,
            text="OR",
            font=("Segoe UI", 9),
            bg=self.bg_color,
            fg="#999999"
        )
        divider_label.pack()
        
        # Login button (secondary action)
        self.login_button = tk.Button(
            main_frame,
            text="Login",
            font=("Segoe UI", 11, "bold"),
            bg=self.accent_color,
            fg="white",
            activebackground=self.accent_hover,
            activeforeground="white",
            relief=tk.FLAT,
            cursor="hand2",
            padx=20,
            pady=12,
            command=self.login
        )
        self.login_button.pack(fill=tk.X, pady=(0, 10))
        
        # Bind hover effects
        self.login_button.bind("<Enter>", lambda e: self.login_button.config(bg=self.accent_hover))
        self.login_button.bind("<Leave>", lambda e: self.login_button.config(bg=self.accent_color))
        
        # Register link
        register_frame = tk.Frame(main_frame, bg=self.bg_color)
        register_frame.pack(fill=tk.X)
        
        register_label = tk.Label(
            register_frame,
            text="Don't have an account?",
            font=("Segoe UI", 9),
            bg=self.bg_color,
            fg=self.text_color
        )
        register_label.pack(side=tk.LEFT)
        
        register_link = tk.Label(
            register_frame,
            text="Register",
            font=("Segoe UI", 9, "underline"),
            bg=self.bg_color,
            fg=self.accent_color,
            cursor="hand2"
        )
        register_link.pack(side=tk.LEFT, padx=(5, 0))
        register_link.bind("<Button-1>", lambda e: self.show_register())
        register_link.bind("<Enter>", lambda e: register_link.config(fg=self.accent_hover))
        register_link.bind("<Leave>", lambda e: register_link.config(fg=self.accent_color))
        
        # Status label
        self.status_label = tk.Label(
            main_frame,
            text="",
            font=("Segoe UI", 9),
            bg=self.bg_color,
            fg="#e74c3c"
        )
        self.status_label.pack(pady=(15, 0))
    
    def show_register(self):
        """Show registration window."""
        register_window = tk.Toplevel(self.root)
        register_window.title("Register")
        register_window.geometry("400x400")
        register_window.resizable(False, False)
        register_window.configure(bg=self.bg_color)
        
        # Center window
        register_window.update_idletasks()
        x = (register_window.winfo_screenwidth() // 2) - (400 // 2)
        y = (register_window.winfo_screenheight() // 2) - (400 // 2)
        register_window.geometry(f'400x400+{x}+{y}')
        
        # Make modal
        register_window.transient(self.root)
        register_window.grab_set()
        
        # Registration form
        main_frame = tk.Frame(register_window, bg=self.bg_color, padx=40, pady=40)
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        title = tk.Label(
            main_frame,
            text="Create Account",
            font=("Segoe UI", 20, "bold"),
            bg=self.bg_color,
            fg=self.accent_color
        )
        title.pack(pady=(0, 30))
        
        # Username
        tk.Label(main_frame, text="Username", font=("Segoe UI", 10), bg=self.bg_color, fg=self.text_color, anchor="w").pack(fill=tk.X, pady=(0, 5))
        reg_username = tk.Entry(main_frame, font=("Segoe UI", 11), relief=tk.FLAT, bd=0, highlightthickness=1, highlightbackground="#cccccc", highlightcolor=self.accent_color, bg="white", fg=self.text_color)
        reg_username.pack(fill=tk.X, ipady=10, pady=(0, 15))
        
        # Password
        tk.Label(main_frame, text="Password", font=("Segoe UI", 10), bg=self.bg_color, fg=self.text_color, anchor="w").pack(fill=tk.X, pady=(0, 5))
        reg_password = tk.Entry(main_frame, font=("Segoe UI", 11), show="•", relief=tk.FLAT, bd=0, highlightthickness=1, highlightbackground="#cccccc", highlightcolor=self.accent_color, bg="white", fg=self.text_color)
        reg_password.pack(fill=tk.X, ipady=10, pady=(0, 15))
        
        # Confirm Password
        tk.Label(main_frame, text="Confirm Password", font=("Segoe UI", 10), bg=self.bg_color, fg=self.text_color, anchor="w").pack(fill=tk.X, pady=(0, 5))
        reg_confirm = tk.Entry(main_frame, font=("Segoe UI", 11), show="•", relief=tk.FLAT, bd=0, highlightthickness=1, highlightbackground="#cccccc", highlightcolor=self.accent_color, bg="white", fg=self.text_color)
        reg_confirm.pack(fill=tk.X, ipady=10, pady=(0, 20))
        
        status_label = tk.Label(main_frame, text="", font=("Segoe UI", 9), bg=self.bg_color, fg="#e74c3c")
        status_label.pack(pady=(0, 10))
        
        def register():
            username = reg_username.get().strip()
            password = reg_password.get()
            confirm = reg_confirm.get()
            
            if not username or not password:
                status_label.config(text="All fields are required.")
                threading.Thread(target=lambda: speak("All fields are required."), daemon=True).start()
                return
            
            if password != confirm:
                status_label.config(text="Passwords do not match.")
                threading.Thread(target=lambda: speak("Passwords do not match."), daemon=True).start()
                return
            
            if len(password) < 6:
                status_label.config(text="Password must be at least 6 characters.")
                threading.Thread(target=lambda: speak("Password must be at least 6 characters."), daemon=True).start()
                return
            
            users = load_users()
            if username in users:
                status_label.config(text="Username already exists.")
                threading.Thread(target=lambda: speak("Username already exists."), daemon=True).start()
                return
            
            users[username] = {
                "password_hash": hash_password(password),
                "role": "user",
                "created": "2024-01-01"
            }
            
            if save_users(users):
                messagebox.showinfo("Success", "Account created successfully!")
                threading.Thread(target=lambda: speak("Account created successfully."), daemon=True).start()
                register_window.destroy()
            else:
                status_label.config(text="Failed to create account.")
                threading.Thread(target=lambda: speak("Failed to create account."), daemon=True).start()
        
        register_btn = tk.Button(
            main_frame,
            text="Register",
            font=("Segoe UI", 11, "bold"),
            bg=self.accent_color,
            fg="white",
            activebackground=self.accent_hover,
            activeforeground="white",
            relief=tk.FLAT,
            cursor="hand2",
            padx=20,
            pady=12,
            command=register
        )
        register_btn.pack(fill=tk.X)
        register_btn.bind("<Enter>", lambda e: register_btn.config(bg=self.accent_hover))
        register_btn.bind("<Leave>", lambda e: register_btn.config(bg=self.accent_color))
        
        reg_username.focus()
        register_window.bind('<Return>', lambda e: register())
    
    def continue_without_login(self):
        """Continue to application without login."""
        self.status_label.config(text="Continuing without login...", fg="#27ae60")
        threading.Thread(target=lambda: speak("Continuing without login."), daemon=True).start()
        self.current_user = None
        self.user_role = "guest"
        self.root.after(500, self.start_application)
    
    def login(self):
        """Handle login attempt."""
        username = self.username_entry.get().strip()
        password = self.password_entry.get()
        
        if not username or not password:
            self.status_label.config(text="Please enter both username and password.")
            threading.Thread(target=lambda: speak("Please enter both username and password."), daemon=True).start()
            return
        
        users = load_users()
        
        if username not in users:
            self.status_label.config(text="Invalid username or password.")
            threading.Thread(target=lambda: speak("Invalid username or password."), daemon=True).start()
            self.password_entry.delete(0, tk.END)
            return
        
        stored_hash = users[username]["password_hash"]
        password_hash = hash_password(password)
        
        if password_hash != stored_hash:
            self.status_label.config(text="Invalid username or password.")
            threading.Thread(target=lambda: speak("Invalid username or password."), daemon=True).start()
            self.password_entry.delete(0, tk.END)
            return
        
        # Successful login
        self.status_label.config(text="Login successful!", fg="#27ae60")
        threading.Thread(target=lambda: speak(f"Login successful. Welcome {username}."), daemon=True).start()
        
        # Store current user
        self.current_user = username
        self.user_role = users[username].get("role", "user")
        
        # Close login window and start main application (if requested)
        self.root.after(500, self.start_application)
    
    def start_application(self):
        """Start the main vision tool application."""
        # Always close the login window
        self.root.destroy()
        if not self.start_main_app:
            # Embedded mode (called from reader3.show_login_screen):
            # simply return control to the caller; reader3 will
            # continue startup and register global hotkeys.
            return
        
        # Standalone mode: import and start the main reader application
        try:
            import reader3
            reader3.main()
        except ImportError:
            messagebox.showerror(
                "Error",
                "Could not start the main application.\nPlease ensure reader3.py is in the same directory.",
            )
        except Exception as e:
            messagebox.showerror("Error", f"Failed to start application:\n{str(e)}")

def main():
    """Main entry point."""
    root = tk.Tk()
    app = LoginScreen(root, start_main_app=True)
    root.mainloop()

if __name__ == "__main__":
    main()



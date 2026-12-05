# Login Screen for Vision Tool

A modern, accessible login interface for the Vision Tool Accessibility Reader.

## Features

- **Modern UI**: Clean, professional design with smooth interactions
- **Accessibility**: Built-in text-to-speech feedback for screen reader users
- **User Management**: Secure password hashing and user registration
- **Default Admin**: Automatically creates admin account on first run

## Default Credentials

On first run, a default admin account is created:
- **Username**: `admin`
- **Password**: `admin123`

⚠️ **Important**: Change the default password after first login!

## Usage

### Starting the Login Screen

```bash
python login.py
```

### Registration

1. Click "Register" link on the login screen
2. Enter username, password, and confirm password
3. Password must be at least 6 characters
4. Click "Register" button

### Login

1. Enter your username and password
2. Press Enter or click "Login" button
3. Upon successful login, the main Vision Tool application will start automatically

## User Data Storage

User accounts are stored in `users.json` in the project root directory. Each user entry contains:
- `password_hash`: SHA256 hash of the password
- `role`: User role (admin/user)
- `created`: Account creation date

## Security Notes

- Passwords are hashed using SHA256
- No plaintext passwords are stored
- For production use, consider implementing:
  - Password strength requirements
  - Account lockout after failed attempts
  - Session management
  - More secure password hashing (bcrypt, Argon2)

## Integration with Main Application

The login screen automatically launches `reader3.py` upon successful authentication. If you want to modify this behavior, edit the `start_application()` method in `login.py`.

## Requirements

- Python 3.6+
- tkinter (usually included with Python)
- pyttsx3 (optional, for accessibility features)

Install pyttsx3:
```bash
pip install pyttsx3
```



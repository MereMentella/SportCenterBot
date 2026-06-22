import os
import sys
import subprocess
from dotenv import load_dotenv

load_dotenv()  # Load keys from .env file

import bot_core
import drive_sync


def main():
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("Error: No API key found. Set GEMINI_API_KEY in your .env file.")
        sys.exit(1)

    bot_core.configure_gemini(api_key)

    print("Loading bot files...")

    try:
        drive_sync.sync_all()
    except Exception as e:
        print(f"⚠️  Initial Drive sync failed, using local files as-is: {e}")

    try:
        model = bot_core.build_model()
    except Exception as e:
        print(f"Error building model: {e}")
        sys.exit(1)

    chat = model.start_chat()

    print("=" * 60)
    print("WhatsApp Sport Center Bot - Interactive Mode")
    print("Type 'quit' or 'יציאה' to exit.")
    print("=" * 60)

    while True:
        try:
            user_input = input("\nYou: ")
            if user_input.strip().lower() in ['quit', 'exit', 'יציאה', 'q']:
                print("\nלהתראות!")
                break
            if not user_input.strip():
                continue
            response = chat.send_message(user_input)
            print(f"\nBot: {response.text.strip()}")
        except KeyboardInterrupt:
            print("\n\nלהתראות!")
            break
        except Exception as e:
            print(f"\nAPI Error: {e}")


def relaunch_in_mac_terminal():
    if sys.platform != "darwin":
        return
    term_program = os.environ.get("TERM_PROGRAM", "")
    if term_program in ["Apple_Terminal", "iTerm.app"] or os.environ.get("RELAUNCHED_IN_TERMINAL") == "1":
        return
    script_path = os.path.abspath(__file__)
    script_dir = os.path.dirname(script_path)
    python_exe = sys.executable
    osascript_command = f"""
    tell application "Terminal"
        activate
        do script "export RELAUNCHED_IN_TERMINAL=1; cd '{script_dir}'; '{python_exe}' '{script_path}'; echo '\\\\nהקש אנטר לסיום...'; read"
    end tell
    """
    subprocess.run(["osascript", "-e", osascript_command])
    sys.exit(0)


if __name__ == "__main__":
    relaunch_in_mac_terminal()
    main()

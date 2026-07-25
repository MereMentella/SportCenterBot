import os
import sys
import subprocess
from dotenv import load_dotenv

load_dotenv()  # Load keys from .env file

import bot_core
import drive_sync


def main():
    try:
        bot_core.configure_providers()
    except RuntimeError as e:
        print(f"Error: {e}")
        sys.exit(1)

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
    print("Sport Center Staff Assistant - Interactive Mode")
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
            response = chat.send_message(bot_core.date_context_prefix(user_input))
            parsed = bot_core.parse_reply(response.text)
            print(f"\nBot: {parsed.reply}")
            if not parsed.resolved:
                flag = "COMPLAINT" if parsed.is_complaint else "info gap"
                print(f"      [unresolved - {flag} - category: {parsed.category}]")
        except KeyboardInterrupt:
            print("\n\nלהתראות!")
            break
        except ValueError as e:
            print(f"\nParse error: {e}")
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

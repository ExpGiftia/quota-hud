# Quota HUD

[简体中文](README.md)

A small desktop widget for monitoring quotas on Windows. The Python/PySide6 and C/Win32 editions run independently.

- View your DeepSeek balance, daily change, and balance ring. When the balance rises above the last successful reading, the ring resets to 100% at the new balance. Restarting resets the reference.
- View five-hour and weekly ChatGPT/Codex usage and reset times, OpenAI organization spending, or local Codex token usage.
- Drag the widget, double-click it to dock it, manage it from the system tray, or toggle it with Ctrl+Alt+Q. It can also hide automatically during fullscreen use.

## Run

Use Windows 10 or 11 x64.

| Edition | Run from source |
| --- | --- |
| Python | Install Python 3.12 and run [启动（调试）.bat](启动（调试）.bat) to set up the environment. Use [启动.vbs](启动.vbs) for later launches. |
| C | Install Visual Studio with the Desktop development with C++ workload. Run build.cmd from [native-c](native-c/), then open out/QuotaHUD.exe. |

Local release artifacts are in `dist`. Extract the edition you want and open its EXE. The C executable runs on its own. Keep the entire Python distribution folder together, including `_internal`.

To build the Python package from the project environment, run the following commands.

```powershell
.\.venv\Scripts\python.exe -m pip install PyInstaller
.\.venv\Scripts\python.exe -m PyInstaller --onedir --windowed --name QuotaHUD-Python app\main.py
```

## Settings and data

Open Settings from the widget or tray context menu. DeepSeek requires an API key. Leave Codex credentials blank to use the local Codex login when available. The Codex usage endpoint may change with the client. OpenAI organization spending requires an Admin Key.

The app writes configuration, cached readings, and balance history to the data directory beside the program. It sends API credentials to the corresponding services when fetching data. To reset local settings and records, exit the app and delete the files in its data directory.

## Local checks

- With the project virtual environment, run tools/selftest.py for layout and balance-ring checks, and tools/contrast.py for light and dark contrast checks.
- After building the C edition, run out\quota-test.exe for parser checks and out\QuotaHUD.exe --smoke-test for window and menu checks. See the [C development notes](native-c/README.md) for details.

## License

The project source is available under the [MIT License](LICENSE). Bundled third-party components retain their own licenses.

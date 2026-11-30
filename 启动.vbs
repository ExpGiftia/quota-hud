Set fso = CreateObject("Scripting.FileSystemObject")
base = fso.GetParentFolderName(WScript.ScriptFullName)
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = base
py = base & "\.venv\Scripts\pythonw.exe"
app = base & "\app\main.py"
sh.Run """" & py & """ """ & app & """", 0, False

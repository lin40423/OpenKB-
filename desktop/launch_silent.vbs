Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = "D:\OpenKB"
shell.Run """D:\OpenKB\.venv\Scripts\pythonw.exe"" ""D:\OpenKB\desktop\openkb_launcher.pyw""", 0, False

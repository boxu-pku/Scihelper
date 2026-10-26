' start_litlib.vbs - LitLib launcher (hidden console host)
' pythonw dies when started with inherited stdio handles; a hidden cmd
' hosting python.exe is the reliable windowless pattern.
Dim sh
Set sh = CreateObject("WScript.Shell")
sh.Run """C:\Users\24114\AppData\Local\Programs\Python\Python314\python.exe"" ""D:\Re-Kang\研究文献库\文献库浏览器\desktop\launcher.py""", 7, False

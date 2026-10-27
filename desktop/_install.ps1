$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut("C:\Users\24114\Desktop\文献库.lnk")
$s.TargetPath = "C:\Windows\System32\wscript.exe"
$s.Arguments = "D:\Re-Kang\研究文献库\文献库浏览器\desktop\启动软件.vbs"
$s.WorkingDirectory = "D:\Re-Kang\研究文献库\文献库浏览器\desktop"
$s.IconLocation = "D:\Re-Kang\研究文献库\文献库浏览器\desktop\_build\app.ico"
$s.WindowStyle = 1
$s.Save()
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut("C:\Users\24114\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\文献库.lnk")
$s.TargetPath = "C:\Windows\System32\wscript.exe"
$s.Arguments = "D:\Re-Kang\研究文献库\文献库浏览器\desktop\启动软件.vbs"
$s.WorkingDirectory = "D:\Re-Kang\研究文献库\文献库浏览器\desktop"
$s.IconLocation = "D:\Re-Kang\研究文献库\文献库浏览器\desktop\_build\app.ico"
$s.WindowStyle = 1
$s.Save()
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut("C:\Users\24114\Desktop\文献库待办.lnk")
$s.TargetPath = "C:\Windows\System32\wscript.exe"
$s.Arguments = "D:\Re-Kang\研究文献库\文献库浏览器\desktop\待办悬浮窗.vbs"
$s.WorkingDirectory = "D:\Re-Kang\研究文献库\文献库浏览器\desktop"
$s.IconLocation = "D:\Re-Kang\研究文献库\文献库浏览器\desktop\_build\app.ico"
$s.WindowStyle = 1
$s.Save()
'OK'

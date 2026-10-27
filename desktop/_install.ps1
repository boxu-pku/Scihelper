# LitLib shortcut installer (generated, literal paths)
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut("C:\Users\24114\Desktop\文献库.lnk")
$s.TargetPath = "C:\Users\24114\AppData\Local\Programs\Python\Python314\python.exe"
$s.Arguments = '"D:\Re-Kang\研究文献库\文献库浏览器\desktop\launcher.py" --bootstrap'
$s.WorkingDirectory = "D:\Re-Kang\研究文献库\文献库浏览器\desktop"
$s.IconLocation = "D:\Re-Kang\研究文献库\文献库浏览器\desktop\_build\app.ico"
$s.WindowStyle = 7
$s.Save()
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut("C:\Users\24114\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\文献库.lnk")
$s.TargetPath = "C:\Users\24114\AppData\Local\Programs\Python\Python314\python.exe"
$s.Arguments = '"D:\Re-Kang\研究文献库\文献库浏览器\desktop\launcher.py" --bootstrap'
$s.WorkingDirectory = "D:\Re-Kang\研究文献库\文献库浏览器\desktop"
$s.IconLocation = "D:\Re-Kang\研究文献库\文献库浏览器\desktop\_build\app.ico"
$s.WindowStyle = 7
$s.Save()$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut("C:\Users\24114\Desktop\文献库待办.lnk")
$s.TargetPath = "C:\Users\24114\AppData\Local\Programs\Python\Python314\python.exe"
$s.Arguments = '"D:\Re-Kang\研究文献库\文献库浏览器\desktop\launcher.py" --bootstrap --float'
$s.WorkingDirectory = "D:\Re-Kang\研究文献库\文献库浏览器\desktop"
$s.IconLocation = "D:\Re-Kang\研究文献库\文献库浏览器\desktop\_build\app.ico"
$s.WindowStyle = 7
$s.Save()
Write-Output 'OK'

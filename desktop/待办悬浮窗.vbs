Option Explicit
Dim files, launcher
Set files = CreateObject("Scripting.FileSystemObject")
launcher = files.BuildPath(files.GetParentFolderName(WScript.ScriptFullName), "launcher.py")
CreateObject("WScript.Shell").Run "python " & Chr(34) & launcher & Chr(34) & " --bootstrap --float", 0, False

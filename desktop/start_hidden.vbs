' start_hidden.vbs - LitLib launcher bridge (P4 fix)
' pythonw dies instantly if it inherits any stdio handle (cmd `start` passes
' console handles); WScript.Shell.Run via COM gives the child NO inherited
' handles, which is the standard way to spawn a windowless background app.
Set a = WScript.Arguments
Dim sh
Set sh = CreateObject("WScript.Shell")
sh.Run """" & a(0) & """ """ & a(1) & """", 0, False

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = appDir & "\.venv\Scripts\pythonw.exe"
If Not fso.FileExists(pyw) Then
    pyw = appDir & "\.venv\Scripts\python.exe"
End If
shell.CurrentDirectory = appDir
shell.Run """" & pyw & """ -m app.main", 1, False

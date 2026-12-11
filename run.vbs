Set objFSO = CreateObject("Scripting.FileSystemObject")
strScriptDir = objFSO.GetParentFolderName(WScript.ScriptFullName)
CreateObject("WScript.Shell").Run "python """ & strScriptDir & "\pil_process.py""", 1, True

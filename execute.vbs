' H-7: 저장소 경로는 스크립트 자신의 위치로 구한다. 하드코딩 절대경로 금지.
Dim fso, scriptPath
Set fso = CreateObject("Scripting.FileSystemObject")
scriptPath = fso.BuildPath(fso.GetParentFolderName(WScript.ScriptFullName), "strong_process.py")
CreateObject("WScript.Shell").Run "python """ & scriptPath & """", 0, True
WScript.Sleep 2000

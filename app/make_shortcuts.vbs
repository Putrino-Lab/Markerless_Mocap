' Makes the ARCHIE shortcuts: on the desktop (ARCHIE) and in the Start menu
' (an ARCHIE folder with those two and Update ARCHIE). Run by make_shortcuts.bat with the
' repository folder as its argument. The shortcuts start cmd.exe with the .bat file, so
' Windows lets them be pinned to the taskbar.
Option Explicit
Dim sh, fs, repo, desk, progs
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
repo = WScript.Arguments(0)
If Right(repo, 1) = "\" Then repo = Left(repo, Len(repo) - 1)
desk = sh.SpecialFolders("Desktop")
progs = sh.SpecialFolders("Programs") & "\ARCHIE"
If Not fs.FolderExists(progs) Then fs.CreateFolder progs

Sub Make(folder, name, bat, desc)
    Dim s
    Set s = sh.CreateShortcut(folder & "\" & name & ".lnk")
    s.TargetPath = sh.ExpandEnvironmentStrings("%ComSpec%")
    s.Arguments = "/c """"" & repo & "\" & bat & """"""
    s.WorkingDirectory = repo
    s.IconLocation = repo & "\app\static\archie.ico, 0"
    s.Description = desc
    s.Save
    WScript.Echo "  made " & folder & "\" & name & ".lnk"
End Sub

Make desk, "ARCHIE", "Start ARCHIE.bat", "ARCHIE: record and process a mocap session"
' Only the real ARCHIE goes on the desktop, so nobody opens practice mode by mistake;
' an older ARCHIE Practice shortcut there is removed (it stays in the Start menu).
If fs.FileExists(desk & "\ARCHIE Practice.lnk") Then
    fs.DeleteFile desk & "\ARCHIE Practice.lnk"
    WScript.Echo "  removed " & desk & "\ARCHIE Practice.lnk (practice is in the Start menu)"
End If
Make progs, "ARCHIE", "Start ARCHIE.bat", "ARCHIE: record and process a mocap session"
Make progs, "ARCHIE Practice", "Practice ARCHIE.bat", "ARCHIE with pretend cameras, for practice"
Make progs, "Update ARCHIE", "Update ARCHIE.bat", "Get the newest ARCHIE code from GitHub"

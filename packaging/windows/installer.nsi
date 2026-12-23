; Cursor Shuffle NSIS Installer Script
; Builds a modern Windows installer with per-user installation (NSIS 3+)

Unicode True

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "Sections.nsh"
!include "StrFunc.nsh"
${UnStrStr}

;--------------------------------------------------------------------
; Configuration
;--------------------------------------------------------------------

!ifndef APP_NAME
    !define APP_NAME "Cursor Shuffle"
!endif
!ifndef APP_ID
    !define APP_ID "io.github.tx207.cursor-shuffle"
!endif
!ifndef PUBLISHER
    !define PUBLISHER "tx207"
!endif
!ifndef WEBSITE
    !define WEBSITE "https://github.com/tx207/cursor-shuffle"
!endif
!ifndef VERSION
    !error "VERSION is not defined. Build through build-windows.ps1 (or pass /DVERSION=x.y.z)."
!endif
!ifndef ARCH
    !define ARCH "x64"
!endif

!ifndef OUTPUT
    !define OUTPUT "..\..\Cursor_Shuffle_Setup_${VERSION}_${ARCH}.exe"
!endif
!ifndef SOURCEDIR
    !define SOURCEDIR "..\..\dist"
!endif

Var UninstallShowKeepInstructions
Var UninstallQuestion
Var UninstallRestoreDefault
Var UninstallKeepGuide
Var PortableUpdate
Var PayloadMoved

;--------------------------------------------------------------------
; Basic Installer Settings
;--------------------------------------------------------------------
Name "${APP_NAME}"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\${APP_NAME}"
InstallDirRegKey HKCU "Software\${APP_ID}" "InstallDir"
RequestExecutionLevel user

;--------------------------------------------------------------------
; Compression (must be set before MUI pages / data / version info)
;--------------------------------------------------------------------
; Use /SOLID lzma for official NSIS builds.
; Only switch back to "zstd" if compiling with a zstd-patched NSIS fork.
SetCompressor /SOLID lzma
SetCompressorDictSize 32

;--------------------------------------------------------------------
; Modern UI
;--------------------------------------------------------------------
!define MUI_ICON "..\..\data\icons\hicolor\scalable\apps\${APP_ID}.ico"
!define MUI_UNICON "..\..\data\icons\hicolor\scalable\apps\${APP_ID}.ico"
!define MUI_FINISHPAGE_RUN "$INSTDIR\cursor-shuffle.exe"
!define MUI_FINISHPAGE_RUN_NOTCHECKED

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "..\..\LICENSE"
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_WELCOME
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_UNPAGE_FINISH

!insertmacro MUI_LANGUAGE "English"
; Add more languages if needed: !insertmacro MUI_LANGUAGE "Vietnamese"

;--------------------------------------------------------------------
; Version & Metadata (after MUI_LANGUAGE so ${LANG_ENGLISH} is defined)
;--------------------------------------------------------------------
!ifndef VI_VERSION
    !error "VI_VERSION is not defined (4-part numeric version). Build through build-windows.ps1."
!endif
VIProductVersion "${VI_VERSION}"
VIFileVersion "${VI_VERSION}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "ProductName" "${APP_NAME}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "CompanyName" "${PUBLISHER}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "LegalCopyright" "GPL-3.0-only"
VIAddVersionKey /LANG=${LANG_ENGLISH} "FileDescription" "Manage and rotate Windows cursor themes"
VIAddVersionKey /LANG=${LANG_ENGLISH} "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "OriginalFilename" "Cursor_Shuffle_Setup_${VERSION}_${ARCH}.exe"

;--------------------------------------------------------------------
; Installer Sections
;--------------------------------------------------------------------
Section "Main" SecMain
    SectionIn RO

    CreateDirectory "$INSTDIR"

    ; An older or portable layout may keep the imported themes inside the app
    ; folder. Move that library to the per-user data directory before the
    ; payload is replaced, so an update can never overwrite or remove it.
    ${If} ${FileExists} "$INSTDIR\themes\*.*"
    ${AndIfNot} ${FileExists} "$LOCALAPPDATA\cursor-shuffle\themes\*.*"
        CreateDirectory "$LOCALAPPDATA\cursor-shuffle"
        Rename "$INSTDIR\themes" "$LOCALAPPDATA\cursor-shuffle\themes"
    ${EndIf}

    ; Keep a rollback copy of the previous PyInstaller payload until the new
    ; files and installer sections all succeed. User data lives outside $INSTDIR.
    SetOutPath "$TEMP"
    Delete "$INSTDIR\cursor-shuffle.exe.previous"
    RMDir /r "$INSTDIR\_internal.previous"
    ${If} ${FileExists} "$INSTDIR\_internal\*.*"
    MovePayload:
        ClearErrors
        Rename "$INSTDIR\_internal" "$INSTDIR\_internal.previous"
        ${If} ${Errors}
            ; Windows does not move a folder with files in use: the app is running.
            ; Going on would leave a mix of two versions, so nothing is changed yet.
            MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION \
                "Cursor Shuffle is still running. Quit it from its tray icon, then select Retry. / Cursor Shuffle vẫn đang chạy. Hãy thoát ứng dụng từ biểu tượng ở khay hệ thống rồi chọn Retry." \
                /SD IDCANCEL IDRETRY MovePayload
            Abort
        ${EndIf}
    ${EndIf}
    IfFileExists "$INSTDIR\cursor-shuffle.exe" 0 +2
    Rename "$INSTDIR\cursor-shuffle.exe" "$INSTDIR\cursor-shuffle.exe.previous"
    ; The tray agent may be running; Windows lets a running program be renamed.
    Delete "$INSTDIR\cursor-shuffle-agent.exe.previous"
    IfFileExists "$INSTDIR\cursor-shuffle-agent.exe" 0 +2
    Rename "$INSTDIR\cursor-shuffle-agent.exe" "$INSTDIR\cursor-shuffle-agent.exe.previous"
    StrCpy $PayloadMoved "1"

    SetOutPath "$INSTDIR"
    File /r "${SOURCEDIR}\*"

    ; A portable copy stays portable: no registration and no uninstaller.
    ${If} $PortableUpdate == "1"
        Return
    ${EndIf}

    ; Save install path and version to registry
    WriteRegStr HKCU "Software\${APP_ID}" "InstallDir" "$INSTDIR"
    WriteRegStr HKCU "Software\${APP_ID}" "Version" "${VERSION}"

    ; Register as installed application (Settings > Apps)
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" \
        "DisplayName" "${APP_NAME}"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" \
        "DisplayVersion" "${VERSION}"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" \
        "Publisher" "${PUBLISHER}"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" \
        "URLInfoAbout" "${WEBSITE}"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" \
        "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" \
        "UninstallString" "$\"$INSTDIR\uninstall.exe$\""
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" \
        "QuietUninstallString" "$\"$INSTDIR\uninstall.exe$\" /S"
    WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" \
        "NoModify" 1
    WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" \
        "NoRepair" 1
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" \
        "DisplayIcon" "$INSTDIR\cursor-shuffle.exe"

    WriteUninstaller "$INSTDIR\uninstall.exe"
SectionEnd

Section "Start Menu Shortcut" SecStartMenu
    SetOutPath "$INSTDIR"
    CreateDirectory "$SMPROGRAMS\${APP_NAME}"

    CreateShortcut "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk" \
        "$INSTDIR\cursor-shuffle.exe" "" "$INSTDIR\cursor-shuffle.exe" 0
    CreateShortcut "$SMPROGRAMS\${APP_NAME}\Uninstall.lnk" \
        "$INSTDIR\uninstall.exe" "" "$INSTDIR\uninstall.exe" 0

    WriteRegStr HKCU "Software\${APP_ID}" "StartMenuFolder" "$SMPROGRAMS\${APP_NAME}"
SectionEnd

Section "Desktop Shortcut" SecDesktop
    SetOutPath "$INSTDIR"
    CreateShortcut "$DESKTOP\${APP_NAME}.lnk" \
        "$INSTDIR\cursor-shuffle.exe" "" "$INSTDIR\cursor-shuffle.exe" 0
SectionEnd

Section "Auto-start" SecAutostart
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "${APP_ID}" \
        "$\"$INSTDIR\cursor-shuffle.exe$\" --background"
SectionEnd

;--------------------------------------------------------------------
; Installer Logic (keep after Sections so Sec* IDs are defined)
;--------------------------------------------------------------------
; Silent usage: installer.exe /S [/NOSTARTMENU] [/NODESKTOP] [/NOAUTOSTART] [/D=path]
Function .onInit
    SetShellVarContext current
    StrCpy $PayloadMoved "0"

    ; Parse optional install flags
    ${GetParameters} $R0

    ClearErrors
    ${GetOptions} $R0 "/NOSTARTMENU" $1
    ${IfNot} ${Errors}
        !insertmacro UnselectSection ${SecStartMenu}
    ${EndIf}

    ClearErrors
    ${GetOptions} $R0 "/NODESKTOP" $1
    ${IfNot} ${Errors}
        !insertmacro UnselectSection ${SecDesktop}
    ${EndIf}

    ClearErrors
    ${GetOptions} $R0 "/NOAUTOSTART" $1
    ${IfNot} ${Errors}
        !insertmacro UnselectSection ${SecAutostart}
    ${EndIf}

    ; The in-app updater runs this installer silently over portable copies too.
    ; Detect them here rather than through a flag, so updaters that shipped in
    ; older releases are covered. Real installs always have uninstall.exe; one
    ; that lost it is still recognised by its registered directory.
    StrCpy $PortableUpdate "0"
    ReadRegStr $0 HKCU "Software\${APP_ID}" "InstallDir"
    ${If} ${Silent}
    ${AndIf} ${FileExists} "$INSTDIR\cursor-shuffle.exe"
    ${AndIfNot} ${FileExists} "$INSTDIR\uninstall.exe"
    ${AndIf} $0 != $INSTDIR
        StrCpy $PortableUpdate "1"
        !insertmacro UnselectSection ${SecStartMenu}
        !insertmacro UnselectSection ${SecDesktop}
        !insertmacro UnselectSection ${SecAutostart}
    ${EndIf}

    ; Check for existing installation (/SD IDYES auto-accepts in silent mode)
    ReadRegStr $0 HKCU "Software\${APP_ID}" "Version"
    ${If} $0 != ""
        MessageBox MB_YESNO|MB_ICONQUESTION \
            "${APP_NAME} (version $0) is already installed.$\n$\nDo you want to install version ${VERSION} over it?" \
            /SD IDYES IDYES Upgrade
        Abort
    Upgrade:
    ${EndIf}
FunctionEnd

Function .onInstSuccess
    ; The new payload is fully installed; now remove the previous app version.
    Delete "$INSTDIR\cursor-shuffle.exe.previous"
    Delete "$INSTDIR\cursor-shuffle-agent.exe.previous"
    RMDir /r "$INSTDIR\_internal.previous"

    ; Refresh shell icons and shortcuts
    System::Call 'shell32.dll::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
FunctionEnd

Function .onInstFailed
    ; The old app was still running and is untouched.
    ${If} $PayloadMoved != "1"
        Return
    ${EndIf}
    ; Remove a partial new payload and restore the old app if installation fails.
    SetOutPath "$TEMP"
    Delete "$INSTDIR\cursor-shuffle.exe"
    RMDir /r "$INSTDIR\_internal"
    IfFileExists "$INSTDIR\cursor-shuffle.exe.previous" 0 +2
    Rename "$INSTDIR\cursor-shuffle.exe.previous" "$INSTDIR\cursor-shuffle.exe"
    IfFileExists "$INSTDIR\_internal.previous" 0 +2
    Rename "$INSTDIR\_internal.previous" "$INSTDIR\_internal"
    IfFileExists "$INSTDIR\cursor-shuffle-agent.exe.previous" 0 +3
    Delete "$INSTDIR\cursor-shuffle-agent.exe"
    Rename "$INSTDIR\cursor-shuffle-agent.exe.previous" "$INSTDIR\cursor-shuffle-agent.exe"
FunctionEnd

;--------------------------------------------------------------------
; Uninstaller
;--------------------------------------------------------------------
Function un.onInit
    SetShellVarContext current
    StrCpy $UninstallShowKeepInstructions "0"
    ; Restore the Windows Default cursor scheme unless the user opts out.
    ; Quiet uninstalls (/S) keep this default and restore without any UI.
    StrCpy $UninstallRestoreDefault "1"

    ; Read the language selected in Automation from the app's JSON settings.
    ; Missing/unreadable settings, including the default "auto", use English.
    IfFileExists "$APPDATA\cursor-shuffle\settings.json" 0 unSetEnglish
    ClearErrors
    FileOpen $0 "$APPDATA\cursor-shuffle\settings.json" r
    IfErrors unSetEnglish
unReadLanguage:
    ClearErrors
    FileRead $0 $1
    IfErrors unLanguageFileDone
    ${UnStrStr} $2 $1 '"language": "vi"'
    StrCmp $2 "" unReadLanguage
    FileClose $0
    Goto unSetVietnamese
unLanguageFileDone:
    FileClose $0
    Goto unSetEnglish
unSetVietnamese:
    StrCpy $UninstallQuestion "Khôi phục con trỏ mặc định của Windows trước khi gỡ ứng dụng?$\n$\nCó: Khôi phục Windows Default ngay (khuyến nghị).$\nKhông: Giữ con trỏ tùy chỉnh hiện tại; hướng dẫn sẽ hiện sau khi gỡ."
    StrCpy $UninstallKeepGuide "Đã giữ con trỏ tùy chỉnh hiện tại. Để bỏ nó sau, mở Settings > Bluetooth & devices > Mouse > Additional mouse settings > Pointers, chọn Windows Default trong Scheme, rồi chọn Apply."
    Goto unLanguageReady
unSetEnglish:
    StrCpy $UninstallQuestion "Restore the Windows default cursor before uninstalling?$\n$\nYes: Restore Windows Default now (recommended).$\nNo: Keep the current custom cursor; instructions will appear afterwards."
    StrCpy $UninstallKeepGuide "Your current custom cursor was kept. To remove it later, open Settings > Bluetooth & devices > Mouse > Additional mouse settings > Pointers, choose Windows Default from the Scheme list, then select Apply."
unLanguageReady:
    ; Quiet uninstall restores the default cursor silently (flag stays "1").
    IfSilent unInitDone
    ; The app only ever writes the per-user HKCU scheme, so the uninstaller
    ; can remove exactly those values itself (see the Uninstall section)
    ; without administrator privileges or a trip through Mouse settings.
    MessageBox MB_YESNO|MB_ICONQUESTION \
        "$UninstallQuestion" /SD IDYES IDYES unInitDone IDNO unKeepCurrent
unKeepCurrent:
    StrCpy $UninstallRestoreDefault "0"
    StrCpy $UninstallShowKeepInstructions "1"
unInitDone:
FunctionEnd

Function un.onUninstSuccess
    ${If} $UninstallShowKeepInstructions == "1"
        MessageBox MB_OK|MB_ICONINFORMATION "$UninstallKeepGuide"
    ${EndIf}
FunctionEnd

Section "Uninstall"
    SetShellVarContext current


    ; Gracefully close the app before removing its executable and runtime.
    IfFileExists "$INSTDIR\cursor-shuffle.exe" 0 unNoRunningApp
    ExecWait '"$INSTDIR\cursor-shuffle.exe" --quit' $0
    ${If} $0 != 0
        MessageBox MB_OK|MB_ICONEXCLAMATION \
            "Cursor Shuffle could not close safely. Close it manually, then run the uninstaller again. / Không thể đóng Cursor Shuffle an toàn. Hãy tự đóng ứng dụng rồi chạy lại trình gỡ cài đặt."
        Abort
    ${EndIf}
unNoRunningApp:

    ; Restore the Windows Default cursor scheme the app overwrote, so the
    ; desktop keeps working after the app (and any generated themes it
    ; referenced) is gone. The app's own --default reset runs first; the
    ; registry deletions below mirror it as a fallback for a missing or
    ; corrupt executable. Keep the value list in sync with
    ; CANONICAL_TO_WIN.values() + ("", "Scheme Source") and the saved scheme
    ; in cursor_shuffle/platforms/windows.py (reset_to_default).
    ${If} $UninstallRestoreDefault == "1"
        IfFileExists "$INSTDIR\cursor-shuffle.exe" 0 unNoExeDefault
        ExecWait '"$INSTDIR\cursor-shuffle.exe" --default' $0
    unNoExeDefault:
        DeleteRegValue HKCU "Control Panel\Cursors" "Arrow"
        DeleteRegValue HKCU "Control Panel\Cursors" "Help"
        DeleteRegValue HKCU "Control Panel\Cursors" "AppStarting"
        DeleteRegValue HKCU "Control Panel\Cursors" "Wait"
        DeleteRegValue HKCU "Control Panel\Cursors" "Crosshair"
        DeleteRegValue HKCU "Control Panel\Cursors" "IBeam"
        DeleteRegValue HKCU "Control Panel\Cursors" "NWPen"
        DeleteRegValue HKCU "Control Panel\Cursors" "No"
        DeleteRegValue HKCU "Control Panel\Cursors" "SizeNS"
        DeleteRegValue HKCU "Control Panel\Cursors" "SizeWE"
        DeleteRegValue HKCU "Control Panel\Cursors" "SizeNWSE"
        DeleteRegValue HKCU "Control Panel\Cursors" "SizeNESW"
        DeleteRegValue HKCU "Control Panel\Cursors" "SizeAll"
        DeleteRegValue HKCU "Control Panel\Cursors" "UpArrow"
        DeleteRegValue HKCU "Control Panel\Cursors" "Hand"
        DeleteRegValue HKCU "Control Panel\Cursors" "Pin"
        DeleteRegValue HKCU "Control Panel\Cursors" "Person"
        DeleteRegValue HKCU "Control Panel\Cursors" ""
        DeleteRegValue HKCU "Control Panel\Cursors" "Scheme Source"
        DeleteRegValue HKCU "Control Panel\Cursors\Schemes" "${APP_NAME}"
        ; SPI_SETCURSORS with SPIF_UPDATEINIFILE | SPIF_SENDCHANGE reloads
        ; the default scheme immediately, without a logoff.
        System::Call 'user32::SystemParametersInfoW(i 0x0057, i 0, p 0, i 3)'
    ${EndIf}

    ; Remove ONLY this app's autostart entry (do NOT use DeleteRegKey on Run!)
    DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "${APP_ID}"

    ; Remove Start Menu shortcuts safely (non-recursive RMDir)
    ReadRegStr $0 HKCU "Software\${APP_ID}" "StartMenuFolder"
    ${If} $0 != ""
        Delete "$0\${APP_NAME}.lnk"
        Delete "$0\Uninstall.lnk"
        RMDir "$0"
    ${EndIf}

    ; Remove Desktop shortcut
    Delete "$DESKTOP\${APP_NAME}.lnk"

    ; Switch working directory out of $INSTDIR before deleting it
    SetOutPath "$TEMP"

    ; Remove this app's payload only.  $INSTDIR can also hold user data
    ; (imported themes, settings, backups) when it was picked manually, reused
    ; from a portable copy, or shared with the data folder, and deleting the
    ; whole tree would destroy it.
    ; Guard against empty path or bare drive root (e.g. C:\)
    StrLen $1 "$INSTDIR"
    ${If} $1 > 3
        Delete "$INSTDIR\cursor-shuffle.exe"
        Delete "$INSTDIR\cursor-shuffle.exe.previous"
        Delete "$INSTDIR\cursor-shuffle-agent.exe"
        Delete "$INSTDIR\cursor-shuffle-agent.exe.previous"
        Delete "$INSTDIR\uninstall.exe"
        RMDir /r "$INSTDIR\_internal"
        RMDir /r "$INSTDIR\_internal.previous"
        ; Non-recursive: the folder goes only when no user data is left in it.
        RMDir "$INSTDIR"
    ${EndIf}

    ; Remove app-specific registry keys
    DeleteRegKey HKCU "Software\${APP_ID}"
    DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}"

    ; Refresh shell
    System::Call 'shell32.dll::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
SectionEnd

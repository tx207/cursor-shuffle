; Cursor Shuffle NSIS Installer Script
; Builds a modern Windows installer with per-user installation (NSIS 3+)

Unicode True

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "Sections.nsh"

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
    !define VERSION "1.1.1"
!endif
!ifndef ARCH
    !define ARCH "x64"
!endif

!ifndef OUTPUT
    !define OUTPUT "Cursor_Shuffle_Setup_${VERSION}_${ARCH}.exe"
!endif
!ifndef SOURCEDIR
    !define SOURCEDIR "dist"
!endif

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
!define MUI_ICON "data\icons\hicolor\scalable\apps\${APP_ID}.ico"
!define MUI_UNICON "data\icons\hicolor\scalable\apps\${APP_ID}.ico"
!define MUI_FINISHPAGE_RUN "$INSTDIR\cursor-shuffle.exe"
!define MUI_FINISHPAGE_RUN_NOTCHECKED

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "LICENSE"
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
    !define VI_VERSION "1.1.1.0"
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
    SetOutPath "$INSTDIR"
    File /r "${SOURCEDIR}\*"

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
    ; Refresh shell icons and shortcuts
    System::Call 'shell32.dll::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
FunctionEnd

;--------------------------------------------------------------------
; Uninstaller
;--------------------------------------------------------------------
Section "Uninstall"
    SetShellVarContext current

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

    ; Guard against empty path or bare drive root (e.g. C:\)
    StrLen $1 "$INSTDIR"
    ${If} $1 > 3
        RMDir /r "$INSTDIR"
    ${EndIf}

    ; Remove app-specific registry keys
    DeleteRegKey HKCU "Software\${APP_ID}"
    DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}"

    ; Refresh shell
    System::Call 'shell32.dll::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
SectionEnd

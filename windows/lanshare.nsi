; One self-unpacking file. First start: unpack to %LOCALAPPDATA%\LanShare\<version>\ (about a
; second), then run the app. Every later start skips straight to running it. No admin rights.
Unicode true
!ifndef VERSION
  !define VERSION "1.1.0"
!endif

Name "LanShare"
Caption "LanShare"
OutFile "${OUT}"
Icon "${ICON}"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 32
InstallDir "$LOCALAPPDATA\LanShare\${VERSION}"
ShowInstDetails nevershow
AutoCloseWindow true
BrandingText " "
ManifestDPIAware true
XPStyle on

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "LanShare"
VIAddVersionKey "FileDescription" "LanShare - share and download files on your network"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Includes Python, Tcl/Tk and GNU Wget. See NOTICE.txt."

Page instfiles

Function LaunchApp
  SetOutPath "$INSTDIR\app"
  ; -I ignores any Python settings already on this computer, so it always runs the bundled one.
  Exec '"$INSTDIR\python\pythonw.exe" -I "$INSTDIR\app\main.pyw"'
FunctionEnd

Function .onInit
  IfFileExists "$INSTDIR\ready.txt" 0 +3
    Call LaunchApp
    Quit
FunctionEnd

Section
  SetOutPath "$INSTDIR"
  DetailPrint "Preparing LanShare. This only happens the first time."
  File /r "${STAGE}/*.*"
  FileOpen $0 "$INSTDIR\ready.txt" w
  FileWrite $0 "${VERSION}"
  FileClose $0
SectionEnd

Function .onInstSuccess
  Call LaunchApp
FunctionEnd

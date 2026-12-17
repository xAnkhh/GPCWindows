; Inno Setup 6.7 or newer. TestInstall is used only in disposable staging directories.
#define AppName "GPCWindows"
#define AppVersion "0.3.0-beta.1"

[Setup]
AppId={{076D9E15-E122-4C8F-8406-E6C98128ACDF}
AppName={#AppName} Beta
AppVersion={#AppVersion}
AppPublisher=GPCWindows contributors
AppPublisherURL=https://github.com/xAnkhh/GPCWindows
DefaultDirName={localappdata}\Programs\GPCWindows Beta
DefaultGroupName=GPCWindows Beta
PrivilegesRequired=lowest
DisableDirPage=no
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
SetupIconFile=gpcwindows.ico
UninstallDisplayIcon={app}\gpcwindows.ico
OutputDir=..\..\dist\installer
OutputBaseFilename=GPCWindows-Setup-{#AppVersion}
ArchiveExtraction=full
Compression=lzma2
SolidCompression=yes
WizardStyle=modern dark hidebevels
WizardImageFile=wizard.png,wizard@2x.png
WizardSmallImageFile=wizard-small.png,wizard-small@2x.png
CloseApplications=yes
RestartApplications=no
ExtraDiskSpaceRequired=800000000
#ifdef TestInstall
Uninstallable=no
UsePreviousAppDir=no
#endif

[Files]
Source: "prepare_runtime.py"; Flags: dontcopy
Source: "{tmp}\runtime\*"; DestDir: "{app}\runtime"; Flags: external ignoreversion recursesubdirs
Source: "..\..\gpcwindows\*"; DestDir: "{app}\runtime\gpcwindows"; Excludes: "__pycache__,*.pyc"; Flags: recursesubdirs ignoreversion
Source: "..\..\gpcwindowsd\*"; DestDir: "{app}\runtime\gpcwindowsd"; Excludes: "__pycache__,*.pyc"; Flags: recursesubdirs ignoreversion
Source: "gpcwindows.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\README.md"; DestDir: "{app}"; Flags: ignoreversion

#ifndef TestInstall
[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Icons]
Name: "{autoprograms}\GPCWindows Beta"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-B -m gpcwindows.gui"; WorkingDir: "{app}\runtime"; IconFilename: "{app}\gpcwindows.ico"
Name: "{autodesktop}\GPCWindows Beta"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-B -m gpcwindows.gui"; WorkingDir: "{app}\runtime"; IconFilename: "{app}\gpcwindows.ico"

[Run]
Filename: "https://github.com/nefarius/ViGEmBus/releases/tag/v1.22.0"; Description: "Open the ViGEmBus driver download page (needed for controller output)"; Flags: shellexec nowait postinstall skipifsilent unchecked; Check: DriverMissing
Filename: "{app}\runtime\pythonw.exe"; Parameters: "-B -m gpcwindows.gui"; WorkingDir: "{app}\runtime"; Description: "Launch GPCWindows Beta"; Flags: nowait postinstall skipifsilent; Check: not DriverMissing
#endif

[Code]
var
  Downloads: TDownloadWizardPage;
  Prepared: Boolean;

function DriverMissing: Boolean;
begin
  Result := not RegKeyExists(HKLM, 'SYSTEM\CurrentControlSet\Services\ViGEmBus');
end;

procedure InitializeWizard;
begin
  Downloads := CreateDownloadPage('Preparing GPCWindows', 'Verifying runtime downloads from Python.org and PyPI', nil);
  Downloads.ShowBaseNameInsteadOfUrl := True;
#include "downloads.iss"
  WizardForm.WelcomeLabel2.Caption := 'Setup downloads about 275 MB. ViGEmBus is a separate driver for controller output.';
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := MemoDirInfo + NewLine + MemoTasksInfo + NewLine + NewLine +
    'Setup downloads about 275 MB from Python.org and PyPI. Allow 2 GB of free space.';
  if DriverMissing then Result := Result + NewLine + NewLine +
    'ViGEmBus was not detected. Install it separately for virtual controller output. Setup does not install drivers.';
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Code: Integer;
begin
  Result := True;
  if (CurPageID <> wpReady) or Prepared then Exit;
  Downloads.Show;
  try
    try
      Downloads.Download;
      Downloads.SetText('Preparing the runtime', 'Unpacking verified packages. This can take a minute.');
      ExtractArchive(ExpandConstant('{tmp}\python.zip'), ExpandConstant('{tmp}\runtime'), '', True, nil);
      ExtractTemporaryFile('prepare_runtime.py');
      if not Exec(ExpandConstant('{tmp}\runtime\python.exe'), '-B "' + ExpandConstant('{tmp}\prepare_runtime.py') + '"',
                  ExpandConstant('{tmp}'), SW_HIDE, ewWaitUntilTerminated, Code) then
        RaiseException(SysErrorMessage(Code));
      if Code <> 0 then RaiseException('Runtime preparation failed. Check available space and retry setup.');
      Prepared := True;
    except
      Result := False;
      if not Downloads.AbortedByUser then
        SuppressibleMsgBox(GetExceptionMessage, mbCriticalError, MB_OK, IDOK);
    end;
  finally
    Downloads.Hide;
  end;
end;

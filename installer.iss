; Inno Setup Script - 1-Klik Installer untuk SmartScanClassifier
; Install Inno Setup (gratis) lalu klik kanan file ini -> Compile

[Setup]
AppName=Smart Scan & Klasifikasi Dokumen
AppVersion=1.0.0
DefaultDirName={autopf}\SmartScanClassifier
DefaultGroupName=Smart Scan Classifier
OutputDir=release
OutputBaseFilename=Setup_SmartScanClassifier_1Klik
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Files]
Source: "dist\SmartScanClassifier\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "INSTALL_NAPS2.bat"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Smart Scan Classifier"; Filename: "{app}\SmartScanClassifier.exe"
Name: "{autodesktop}\Smart Scan Classifier"; Filename: "{app}\SmartScanClassifier.exe"

[Run]
Filename: "{app}\SmartScanClassifier.exe"; Description: "Jalankan Smart Scan Classifier sekarang"; Flags: nowait postinstall skipifsilent

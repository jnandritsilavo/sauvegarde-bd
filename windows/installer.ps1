<#
.SYNOPSIS
    Installe SauvegardeBD pour l'utilisateur actuel (sans droits administrateur).

.DESCRIPTION
    - Copie SauvegardeBD dans %LOCALAPPDATA%\Programs\SauvegardeBD.
    - Ajoute un raccourci dans le menu Démarrer (et sur le Bureau avec -Bureau).
    - Ajoute la commande sauvegarde-bd au PATH de l'utilisateur.
    - Inscrit SauvegardeBD dans Paramètres > Applications, pour le désinstaller.

    Vos tâches et le journal restent dans %APPDATA%\SauvegardeBD : réinstaller
    ou mettre à jour ne les touche pas.

    Deux façons d'installer :
    - depuis le dossier SauvegardeBD-windows (fichier SauvegardeBD.exe), rien d'autre à installer ;
    - depuis le code source (dossier windows du dépôt), Python 3.9 ou plus récent doit être installé.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File installer.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File installer.ps1 -Bureau -SansPath
#>
param(
    [string]$Destination = (Join-Path $env:LOCALAPPDATA 'Programs\SauvegardeBD'),
    [switch]$Bureau,
    [switch]$SansPath,
    [switch]$Silencieux
)

$ErrorActionPreference = 'Stop'
$Version = '1.0.0'
$Ici = $PSScriptRoot
$CleDesinstallation = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\SauvegardeBD'

function Ecrire([string]$Texte) { if (-not $Silencieux) { Write-Host $Texte } }

function Trouver-Python {
    # Renvoie le chemin de python.exe (3.9 ou plus, avec Tkinter), ou $null.
    $test = 'import sys, tkinter; assert sys.version_info >= (3, 9); print(sys.executable)'
    foreach ($essai in 'py -3', 'python', 'python3') {
        $morceaux = $essai -split ' '
        $commande = Get-Command $morceaux[0] -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $commande) { continue }
        $arguments = @($morceaux | Select-Object -Skip 1) + @('-c', $test)
        try {
            $sortie = & $commande.Source @arguments 2>$null | Select-Object -Last 1
            if ($LASTEXITCODE -eq 0 -and $sortie -and (Test-Path $sortie.Trim())) { return $sortie.Trim() }
        } catch { }
    }
    return $null
}

function Creer-Raccourci([string]$Chemin, [string]$Cible, [string]$Arguments, [string]$Icone) {
    $dossier = Split-Path $Chemin
    if (-not (Test-Path $dossier)) { New-Item -ItemType Directory -Path $dossier -Force | Out-Null }
    $shell = New-Object -ComObject WScript.Shell
    $raccourci = $shell.CreateShortcut($Chemin)
    $raccourci.TargetPath = $Cible
    $raccourci.Arguments = $Arguments
    $raccourci.WorkingDirectory = $Destination
    $raccourci.Description = 'Sauvegardes planifiées de bases MySQL, PostgreSQL et SQL Server'
    if ($Icone) { $raccourci.IconLocation = $Icone }
    $raccourci.Save()
}

# --- Quelle version installer ? ------------------------------------------------
$exe = Join-Path $Ici 'SauvegardeBD.exe'
$sources = Split-Path $Ici -Parent
if (Test-Path $exe) {
    $mode = 'exe'
} elseif (Test-Path (Join-Path $sources 'sauvegarde_bd\gui.py')) {
    $mode = 'source'
    $python = Trouver-Python
    if (-not $python) {
        throw 'Python 3.9 ou plus récent (avec Tkinter) est introuvable. Installez-le depuis https://www.python.org/downloads/ en cochant « Add python.exe to PATH », ou utilisez la version SauvegardeBD-windows.zip qui n''a pas besoin de Python.'
    }
    $pythonw = Join-Path (Split-Path $python) 'pythonw.exe'
    if (-not (Test-Path $pythonw)) { $pythonw = $python }
} else {
    throw "Ni SauvegardeBD.exe ni le code source n'ont été trouvés à côté de ce script ($Ici)."
}

Ecrire "Installation de SauvegardeBD $Version dans $Destination"
New-Item -ItemType Directory -Path $Destination -Force | Out-Null

# --- Copie des fichiers -------------------------------------------------------
if ($mode -eq 'exe') {
    Copy-Item $exe $Destination -Force
    $cli = Join-Path $Ici 'sauvegarde-bd.exe'
    if (Test-Path $cli) { Copy-Item $cli $Destination -Force }
    $cible = Join-Path $Destination 'SauvegardeBD.exe'
    $argumentsCible = ''
    $icone = "$cible,0"
} else {
    $paquet = Join-Path $Destination 'sauvegarde_bd'
    if (Test-Path $paquet) { Remove-Item $paquet -Recurse -Force }
    Copy-Item (Join-Path $sources 'sauvegarde_bd') $Destination -Recurse -Force
    Get-ChildItem $paquet -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
    foreach ($fichier in 'SauvegardeBD.pyw', 'sauvegarde-bd-cli.py') {
        Copy-Item (Join-Path $sources $fichier) $Destination -Force
    }
    $commandeCli = "@echo off`r`n""$python"" ""%~dp0sauvegarde-bd-cli.py"" %*`r`n"
    [System.IO.File]::WriteAllText((Join-Path $Destination 'sauvegarde-bd.cmd'), $commandeCli, [System.Text.Encoding]::ASCII)
    $cible = $pythonw
    $argumentsCible = '"' + (Join-Path $Destination 'SauvegardeBD.pyw') + '"'
    $icone = "$env:SystemRoot\System32\shell32.dll,8"
}
foreach ($fichier in 'desinstaller.ps1', 'LICENSE', 'LISEZMOI.txt') {
    foreach ($origine in (Join-Path $Ici $fichier), (Join-Path $sources $fichier)) {
        if (Test-Path $origine) { Copy-Item $origine $Destination -Force; break }
    }
}
Set-Content -Path (Join-Path $Destination 'sauvegarde-bd-installe.txt') -Value "SauvegardeBD $Version ($mode)" -Encoding UTF8

# --- Raccourcis ---------------------------------------------------------------
Creer-Raccourci (Join-Path ([Environment]::GetFolderPath('Programs')) 'SauvegardeBD.lnk') $cible $argumentsCible $icone
Ecrire '  Raccourci ajouté au menu Démarrer.'
if ($Bureau) {
    Creer-Raccourci (Join-Path ([Environment]::GetFolderPath('Desktop')) 'SauvegardeBD.lnk') $cible $argumentsCible $icone
    Ecrire '  Raccourci ajouté au Bureau.'
}

# --- PATH (commande sauvegarde-bd) ---------------------------------------------
if (-not $SansPath) {
    $path = [Environment]::GetEnvironmentVariable('Path', 'User')
    $morceaux = @($path -split ';' | Where-Object { $_ })
    if ($morceaux -notcontains $Destination) {
        [Environment]::SetEnvironmentVariable('Path', (($morceaux + $Destination) -join ';'), 'User')
        Ecrire '  Commande sauvegarde-bd ajoutée au PATH (ouvrez une nouvelle fenêtre de terminal).'
    }
}

# --- Paramètres > Applications --------------------------------------------------
$desinstaller = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $Destination 'desinstaller.ps1') + '"'
New-Item -Path $CleDesinstallation -Force | Out-Null
$valeurs = @{
    DisplayName     = 'SauvegardeBD'
    DisplayVersion  = $Version
    Publisher       = 'jnandritsilavo'
    InstallLocation = $Destination
    DisplayIcon     = ($icone -split ',')[0]
    UninstallString = $desinstaller
    URLInfoAbout    = 'https://github.com/jnandritsilavo/sauvegarde-bd'
}
foreach ($nom in $valeurs.Keys) { Set-ItemProperty -Path $CleDesinstallation -Name $nom -Value $valeurs[$nom] }
Set-ItemProperty -Path $CleDesinstallation -Name NoModify -Value 1 -Type DWord
Set-ItemProperty -Path $CleDesinstallation -Name NoRepair -Value 1 -Type DWord

Ecrire ''
Ecrire 'SauvegardeBD est installé. Ouvrez-le depuis le menu Démarrer.'
Ecrire 'Les tâches déjà planifiées dans Windows continuent de fonctionner si le dossier d''installation n''a pas changé.'

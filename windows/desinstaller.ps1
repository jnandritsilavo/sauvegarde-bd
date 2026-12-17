<#
.SYNOPSIS
    Désinstalle SauvegardeBD (raccourcis, PATH, tâches planifiées, dossier d'installation).

.DESCRIPTION
    Les tâches du dossier SauvegardeBD du Planificateur de tâches sont retirées,
    car elles lanceraient un programme qui n'existe plus.
    Vos réglages et le journal (%APPDATA%\SauvegardeBD) sont gardés, sauf avec
    -AvecDonnees. Les fichiers de sauvegarde ne sont jamais supprimés.
#>
param(
    [string]$Destination = (Join-Path $env:LOCALAPPDATA 'Programs\SauvegardeBD'),
    [switch]$AvecDonnees,
    [switch]$Silencieux
)

$ErrorActionPreference = 'Stop'
$CleDesinstallation = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\SauvegardeBD'

function Ecrire([string]$Texte) { if (-not $Silencieux) { Write-Host $Texte } }

if (Test-Path $CleDesinstallation) {
    $enregistre = (Get-ItemProperty $CleDesinstallation -ErrorAction SilentlyContinue).InstallLocation
    if ($enregistre -and -not $PSBoundParameters.ContainsKey('Destination')) { $Destination = $enregistre }
}

# --- Tâches planifiées -------------------------------------------------------------
try {
    $taches = @(Get-ScheduledTask -TaskPath '\SauvegardeBD\' -ErrorAction SilentlyContinue)
    foreach ($t in $taches) {
        Unregister-ScheduledTask -TaskName $t.TaskName -TaskPath '\SauvegardeBD\' -Confirm:$false
        Ecrire "  Tâche planifiée retirée : $($t.TaskName)"
    }
    if ($taches.Count -gt 0) {
        $service = New-Object -ComObject Schedule.Service
        $service.Connect()
        try { $service.GetFolder('\').DeleteFolder('SauvegardeBD', 0) } catch { }
    }
} catch {
    Ecrire "  Impossible de retirer les tâches planifiées : $($_.Exception.Message)"
}

foreach ($dossier in [Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop')) {
    $raccourci = Join-Path $dossier 'SauvegardeBD.lnk'
    if (Test-Path $raccourci) { Remove-Item $raccourci -Force; Ecrire "  Raccourci retiré : $raccourci" }
}

$path = [Environment]::GetEnvironmentVariable('Path', 'User')
if ($path) {
    $morceaux = @($path -split ';' | Where-Object { $_ -and ($_.TrimEnd('\') -ne $Destination.TrimEnd('\')) })
    $nouveau = $morceaux -join ';'
    if ($nouveau -ne $path) {
        [Environment]::SetEnvironmentVariable('Path', $nouveau, 'User')
        Ecrire '  Retiré du PATH.'
    }
}

if (Test-Path $CleDesinstallation) { Remove-Item $CleDesinstallation -Recurse -Force }

# Ne supprime le dossier que s'il a bien été créé par l'installateur.
if (Test-Path (Join-Path $Destination 'sauvegarde-bd-installe.txt')) {
    Set-Location $env:TEMP
    Remove-Item $Destination -Recurse -Force
    Ecrire "  Dossier supprimé : $Destination"
} elseif (Test-Path $Destination) {
    Ecrire "  Dossier laissé en place (pas créé par l'installateur) : $Destination"
}

if ($AvecDonnees) {
    $donnees = Join-Path $env:APPDATA 'SauvegardeBD'
    if (Test-Path $donnees) { Remove-Item $donnees -Recurse -Force; Ecrire '  Réglages et journal supprimés.' }
} else {
    Ecrire "  Vos tâches et le journal restent dans $env:APPDATA\SauvegardeBD."
}

Ecrire 'SauvegardeBD est désinstallé. Les fichiers de sauvegarde n''ont pas été touchés.'
if (-not $Silencieux -and $Host.Name -eq 'ConsoleHost') { Read-Host 'Appuyez sur Entrée pour fermer' | Out-Null }

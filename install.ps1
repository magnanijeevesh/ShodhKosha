# Install or update ShodhKosha on Windows. In PowerShell:
#   irm https://github.com/magnanijeevesh/ShodhKosha/releases/latest/download/install.ps1 | iex
# It needs no administrator rights. Your library is not touched.
& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'  # the progress bar makes downloads very slow
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $url = 'https://github.com/magnanijeevesh/ShodhKosha/releases/latest/download/ShodhKosha-Windows-x64.zip'
    $programs = Join-Path $env:LOCALAPPDATA 'Programs'
    $target = Join-Path $programs 'ShodhKosha'

    if (Get-Process -Name ShodhKosha -ErrorAction SilentlyContinue) {
        throw 'ShodhKosha is open. Close it, then run this again.'
    }
    $work = Join-Path ([IO.Path]::GetTempPath()) ('ShodhKosha-' + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $work | Out-Null
    try {
        $package = $env:SHODHKOSHA_PACKAGE  # for testing
        if (-not $package) {
            $package = Join-Path $work 'ShodhKosha.zip'
            Write-Host 'Downloading ShodhKosha...'
            Invoke-WebRequest -Uri $url -OutFile $package -UseBasicParsing
        }
        Expand-Archive -Path $package -DestinationPath $work
        $new = Join-Path $work 'ShodhKosha'
        if (-not (Test-Path (Join-Path $new 'ShodhKosha.exe'))) { throw 'The download is incomplete.' }
        New-Item -ItemType Directory -Path $programs -Force | Out-Null
        if (Test-Path $target) { Remove-Item $target -Recurse -Force }
        Move-Item $new $target

        $shell = New-Object -ComObject WScript.Shell
        foreach ($place in 'Desktop', 'Programs') {  # desktop and Start menu
            $folder = [Environment]::GetFolderPath($place)
            if (-not $folder) { continue }
            $shortcut = $shell.CreateShortcut((Join-Path $folder 'ShodhKosha.lnk'))
            $shortcut.TargetPath = Join-Path $target 'ShodhKosha.exe'
            $shortcut.WorkingDirectory = $target
            $shortcut.Save()
        }
        Write-Host 'Installed. Open ShodhKosha from the Start menu or the desktop.'
    }
    finally { Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue }
}

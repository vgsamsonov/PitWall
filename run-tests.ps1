$ErrorActionPreference = 'Stop'
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    $env:Path = "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin;$env:Path"
}

function Invoke-PitWallDocker {
    & docker @args
    if ($LASTEXITCODE -ne 0) { throw "Docker failed ($LASTEXITCODE): $args" }
}

Push-Location $PSScriptRoot
$testName = 'pitwall-check-' + [guid]::NewGuid().ToString('N').Substring(0, 10)
$dir = "runs/$testName"
$started = $false
try {
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    Invoke-PitWallDocker build -t pitwall:pw6 .
    Invoke-PitWallDocker run -d --name $testName pitwall:pw6
    $started = $true
    $runtime = @(
        Invoke-PitWallDocker version --format 'Docker engine {{.Server.Version}}'
        Invoke-PitWallDocker inspect --format 'Container {{.Name}} | {{.State.Status}} | image {{.Image}}' $testName
        Invoke-PitWallDocker exec $testName python --version
        Invoke-PitWallDocker exec $testName python -m pip freeze
    )
    $runtime | Set-Content -Encoding ascii "$dir/runtime.txt"
    $runtime | Select-Object -First 3
    Invoke-PitWallDocker cp tests/acceptance.py "${testName}:/tmp/acceptance.py"
    Invoke-PitWallDocker exec $testName python /tmp/acceptance.py --out /tmp/check
    Invoke-PitWallDocker cp "${testName}:/tmp/check/." $dir
    Write-Host "Saved $dir"
} finally {
    if ($started) { & docker rm -f $testName | Out-Null }
    Pop-Location
}

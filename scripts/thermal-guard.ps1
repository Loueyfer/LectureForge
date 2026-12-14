<#
  Thermal guard for running LectureForge on a PC with weak CPU cooling.

  Reads the CPU temperature (Tctl/Tdie) from LibreHardwareMonitor's web server (Options → Remote Web Server,
  default port 8085). When it reaches -HighC, all LectureForge containers are frozen with `docker pause`
  (their CPU load drops to zero, jobs resume exactly where they stopped); when it falls to -LowC they are
  resumed with `docker unpause`.

    powershell -ExecutionPolicy Bypass -File scripts\thermal-guard.ps1            # 80 C / 70 C
    powershell -ExecutionPolicy Bypass -File scripts\thermal-guard.ps1 -Once      # print temperature and exit
#>
param(
    [double]$HighC = 80,
    [double]$LowC = 70,
    [int]$IntervalSec = 5,
    [string]$Url = "http://localhost:8085/data.json",
    [string]$ProjectName = "lectureforge",
    [string]$LogFile = "",
    [switch]$Once
)

function Get-CpuTemp {
    try {
        $j = (Invoke-WebRequest -UseBasicParsing $Url -TimeoutSec 3).Content | ConvertFrom-Json
    } catch { return $null }
    $found = New-Object System.Collections.Generic.List[double]
    function Walk($node, $inCpu) {
        foreach ($c in $node.Children) {
            $cpu = $inCpu -or ($c.Text -match 'Ryzen|Intel|Core\(TM\)|CPU$')
            if ($cpu -and $c.Text -match 'Tctl|Tdie|Package|Core \(' -and $c.Value -match '^([\d,\.]+)\s*\S*C$') {
                $found.Add([double]($Matches[1] -replace ',', '.'))  # $Matches is from the last -match
            }
            Walk $c $cpu
        }
    }
    Walk $j $false
    if ($found.Count -eq 0) { return $null }
    return ($found | Measure-Object -Maximum).Maximum
}

function Write-Log($msg) {
    $line = "{0:HH:mm:ss} {1}" -f (Get-Date), $msg
    Write-Output $line
    if ($LogFile) { Add-Content -Path $LogFile -Value $line }
}

function Get-Containers {
    docker ps -a --filter "label=com.docker.compose.project=$ProjectName" --format "{{.Names}} {{.State}}" 2>$null
}

if ($Once) { $t = Get-CpuTemp; if ($null -eq $t) { "unknown" } else { "{0:N1}" -f $t }; exit 0 }

$paused = $false
Write-Log "thermal guard started: pause at >= $HighC C, resume at <= $LowC C"
while ($true) {
    $t = Get-CpuTemp
    if ($null -ne $t) {
        if (-not $paused -and $t -ge $HighC) {
            $running = Get-Containers | Where-Object { $_ -match ' running$' } | ForEach-Object { ($_ -split ' ')[0] }
            if ($running) { docker pause @running *> $null }
            $paused = $true
            Write-Log ("CPU {0:N1} C -> paused {1} container(s)" -f $t, @($running).Count)
        } elseif ($paused -and $t -le $LowC) {
            $frozen = Get-Containers | Where-Object { $_ -match ' paused$' } | ForEach-Object { ($_ -split ' ')[0] }
            if ($frozen) { docker unpause @frozen *> $null }
            $paused = $false
            Write-Log ("CPU {0:N1} C -> resumed {1} container(s)" -f $t, @($frozen).Count)
        }
    }
    Start-Sleep -Seconds $IntervalSec
}

param([Parameter(Mandatory = $true)][string]$ArtifactsRoot)
$ErrorActionPreference = 'Stop'

function Get-Sha256([string]$path) {
    return (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
}

$root = (Resolve-Path -LiteralPath $ArtifactsRoot).Path
$paths = @(
    (Join-Path $root 'reviewer-1\reviewer-1-blank-review.xlsx'),
    (Join-Path $root 'reviewer-2\reviewer-2-blank-review.xlsx')
)
$before = @{}
$excel = $null
$workbook = $null
try {
    foreach ($path in $paths) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing reviewer workbook: $path" }
        $before[$path] = Get-Sha256 $path
    }
    $excel = New-Object -ComObject Excel.Application
    $excel.Visible = $false
    $excel.DisplayAlerts = $false
    $excel.AskToUpdateLinks = $false
    $excel.EnableEvents = $false
    $totalFormulas = 0
    $totalSessions = 0
    foreach ($path in $paths) {
        $workbook = $excel.Workbooks.Open($path, 0, $true)
        $excel.CalculateFullRebuild()
        if ($workbook.Worksheets.Count -ne 26) { throw "Expected 26 sheets in $path, got $($workbook.Worksheets.Count)" }
        $sessionSheets = @($workbook.Worksheets | Where-Object { $_.Name -match '^R\d{2}$' })
        if ($sessionSheets.Count -ne 24) { throw "Expected 24 session sheets in $path, got $($sessionSheets.Count)" }
        $aliases = @{}
        foreach ($sheet in $sessionSheets) {
            if ($aliases.ContainsKey($sheet.Name)) { throw "Duplicate alias $($sheet.Name) in $path" }
            $aliases[$sheet.Name] = $true
            for ($row = 4; $row -le 7; $row++) {
                for ($col = 2; $col -le 5; $col++) {
                    $cell = $sheet.Cells.Item($row, $col)
                    if (-not $cell.HasFormula) { throw "Missing score formula $($sheet.Name)!$($cell.Address) in $path" }
                    if ([string]$cell.Text -match '^#(REF!|DIV/0!|VALUE!|NAME\?|N/A|NUM!|NULL!|SPILL!|CALC!)$') {
                        throw "Formula error $($sheet.Name)!$($cell.Address)=$($cell.Text) in $path"
                    }
                    $totalFormulas++
                }
            }
            try {
                $formulaErrors = $sheet.UsedRange.SpecialCells(-4123, 16) # formulas whose result is an Excel error
                if ($formulaErrors.CountLarge -gt 0) { throw "Formula errors in $($sheet.Name)" }
            } catch {
                if ($_.Exception.HResult -ne -2146827284) { throw }
            }
            try {
                $reviewInputs = $sheet.Cells.SpecialCells(-4174) # cells with data validation
                foreach ($input in $reviewInputs.Cells) {
                    if ($null -ne $input.Value2 -and [string]$input.Value2 -ne '') {
                        throw "Unexpected prefilled review input $($sheet.Name)!$($input.Address) in $path"
                    }
                }
            } catch {
                if ($_.Exception.HResult -ne -2146827284) { throw }
            }
            $totalSessions++
        }
        $workbook.Close($false)
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($workbook)
        $workbook = $null
    }
    if ($totalSessions -ne 48 -or $totalFormulas -ne 768) { throw "Expected 48 sessions/768 formulas, got $totalSessions/$totalFormulas" }
} finally {
    if ($workbook) { $workbook.Close($false); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($workbook) }
    if ($excel) { $excel.Quit(); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($excel) }
    [GC]::Collect(); [GC]::WaitForPendingFinalizers()
}
foreach ($path in $paths) {
    $after = Get-Sha256 $path
    if ($after -ne $before[$path]) { throw "Workbook hash changed during read-only verification: $path" }
}
Write-Output "Read-only Excel check passed: 48 sessions, 768 formulas recalculated, validation inputs blank, and both workbook hashes unchanged."

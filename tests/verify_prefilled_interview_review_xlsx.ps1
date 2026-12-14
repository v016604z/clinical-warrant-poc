param(
    [Parameter(Mandatory = $true)][string]$SourceRoot,
    [Parameter(Mandatory = $true)][string]$OutputRoot,
    [int]$ExpectedReviewer1Questions = 237,
    [int]$ExpectedReviewer2Questions = 269
)
$ErrorActionPreference = 'Stop'

function Get-Sha256([string]$Path) {
    (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Get-QuestionStart($Sheet) {
    $last = [int]($Sheet.UsedRange.Row + $Sheet.UsedRange.Rows.Count - 1)
    for ($row = 1; $row -le $last; $row++) {
        if ([string]$Sheet.Cells.Item($row, 1).Value2 -ceq '序號' -and
            [string]$Sheet.Cells.Item($row, 2).Value2 -ceq '問題／資訊請求單位' -and
            [string]$Sheet.Cells.Item($row, 3).Value2 -ceq '判定' -and
            [string]$Sheet.Cells.Item($row, 4).Value2 -ceq '判斷理由') {
            return $row + 1
        }
    }
    throw "Question inventory not found: $($Sheet.Name)"
}

function SameValue($left, $right) {
    if ($null -eq $left -or $null -eq $right) { return $null -eq $left -and $null -eq $right }
    return [string]$left -ceq [string]$right
}

$sourceRootPath = (Resolve-Path -LiteralPath $SourceRoot).Path
$outputRootPath = (Resolve-Path -LiteralPath $OutputRoot).Path
$specs = @(
    @{ Reviewer = 1; Name = 'reviewer-1'; Expected = $ExpectedReviewer1Questions },
    @{ Reviewer = 2; Name = 'reviewer-2'; Expected = $ExpectedReviewer2Questions }
)
$files = @{}
foreach ($spec in $specs) {
    $source = Join-Path $sourceRootPath "$($spec.Name)\$($spec.Name)-blank-review.xlsx"
    $output = Join-Path $outputRootPath "$($spec.Name)\$($spec.Name)-review.xlsx"
    foreach ($path in @($source, $output)) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing workbook: $path" }
        $files[$path] = Get-Sha256 $path
    }
    $spec.Source = $source
    $spec.Output = $output
}

$excel = $null
$sourceBook = $null
$outputBook = $null
$totalSessions = 0
$totalMetrics = 0
$totalQuestions = 0
$totalSavedInputs = 0
try {
    $excel = New-Object -ComObject Excel.Application
    $excel.Visible = $false
    $excel.DisplayAlerts = $false
    $excel.AskToUpdateLinks = $false
    $excel.EnableEvents = $false
    foreach ($spec in $specs) {
        $sourceBook = $excel.Workbooks.Open($spec.Source, 0, $true)
        $outputBook = $excel.Workbooks.Open($spec.Output, 0, $true)
        if ($sourceBook.Worksheets.Count -ne 26 -or $outputBook.Worksheets.Count -ne 26) {
            throw "Expected 26 worksheets for $($spec.Name)"
        }
        $excel.CalculateFullRebuild()
        $sessions = @($outputBook.Worksheets | Where-Object { $_.Name -match '^R\d{2}$' })
        if ($sessions.Count -ne 24) { throw "Expected 24 sessions for $($spec.Name)" }
        $reviewerQuestions = 0
        foreach ($sheet in $sessions) {
            $start = Get-QuestionStart $sheet
            $sourceSheet = $sourceBook.Worksheets.Item($sheet.Name)
            $sessionQuestions = 0
            $unassessed = $false
            for ($row = $start; $row -lt ($start + 60); $row++) {
                $text = $sheet.Cells.Item($row, 2).Value2
                if ($null -ne $text -and [string]$text -ne '') {
                    $sessionQuestions++
                    $reviewerQuestions++
                    if ($sheet.Cells.Item($row, 2).HasFormula) { throw "Question unit must be text: $($sheet.Name)!B$row" }
                    if ($null -ne $sheet.Cells.Item($row, 3).Value2 -and [string]$sheet.Cells.Item($row, 3).Value2 -ne '') {
                        throw "Prefill unexpectedly assigned a judgment: $($sheet.Name)!C$row"
                    }
                    if ($null -ne $sheet.Cells.Item($row, 4).Value2 -and [string]$sheet.Cells.Item($row, 4).Value2 -ne '') {
                        throw "Prefill unexpectedly assigned a reason: $($sheet.Name)!D$row"
                    }
                    if ($null -ne $sourceSheet.Cells.Item($row, 2).Value2 -and [string]$sourceSheet.Cells.Item($row, 2).Value2 -ne '') {
                        throw "Source question cell was already occupied: $($sheet.Name)!B$row"
                    }
                    $unassessed = $true
                }
                foreach ($column in 3, 4) {
                    if (-not (SameValue $sourceSheet.Cells.Item($row, $column).Value2 $sheet.Cells.Item($row, $column).Value2)) {
                        throw "Human judgment/reason changed: $($sheet.Name)!$($sheet.Cells.Item($row, $column).get_Address())"
                    }
                }
            }
            if ($sessionQuestions -lt 1 -or $sessionQuestions -gt 60) { throw "Invalid question count $sessionQuestions in $($sheet.Name)" }
            if ($unassessed) {
                foreach ($address in 'B7', 'C7', 'D7') {
                    if ($null -ne $sheet.Range($address).Value2 -and [string]$sheet.Range($address).Value2 -ne '') {
                        throw "Question score inferred before human judgment: $($sheet.Name)!$address"
                    }
                }
            }
            for ($row = 4; $row -le 7; $row++) {
                for ($column = 2; $column -le 5; $column++) {
                    $cell = $sheet.Cells.Item($row, $column)
                    if (-not $cell.HasFormula) { throw "Missing score formula: $($sheet.Name)!$($cell.get_Address())" }
                    if (-not (SameValue $sourceSheet.Cells.Item($row, $column).Formula $cell.Formula)) {
                        throw "Score formula changed: $($sheet.Name)!$($cell.get_Address())"
                    }
                    if ([string]$cell.Text -match '^#(REF!|DIV/0!|VALUE!|NAME\?|N/A|NUM!|NULL!|SPILL!|CALC!)$') {
                        throw "Formula error: $($sheet.Name)!$($cell.get_Address())=$($cell.Text)"
                    }
                    $totalMetrics++
                }
            }
            $auditCell = $sheet.Cells.Find('已完成提問盤點？', $sheet.Cells.Item(1, 1), -4163, 1, 1, 1, $false)
            if ($auditCell -and -not (SameValue $sourceSheet.Cells.Item($auditCell.Row, 3).Value2 $sheet.Cells.Item($auditCell.Row, 3).Value2)) {
                throw "Human audit status changed: $($sheet.Name)!C$($auditCell.Row)"
            }
            try {
                $errors = $sheet.UsedRange.SpecialCells(-4123, 16)
                if ($errors.CountLarge -gt 0) { throw "Formula errors in $($sheet.Name)" }
            } catch {
                if ($_.Exception.HResult -ne -2146827284) { throw }
            }
            $totalSessions++
        }
        if ($reviewerQuestions -ne $spec.Expected) {
            throw "Expected $($spec.Expected) questions for $($spec.Name), got $reviewerQuestions"
        }
        if ($spec.Reviewer -eq 2) {
            $r25 = $outputBook.Worksheets.Item('R25')
            if ([string]$r25.Range('C87').Value2 -cne '已確認無提問') { throw 'R25 audit status changed' }
            $r25Count = 0
            for ($row = 89; $row -le 148; $row++) {
                if ($null -ne $r25.Cells.Item($row, 2).Value2 -and [string]$r25.Cells.Item($row, 2).Value2 -ne '') { $r25Count++ }
            }
            if ($r25Count -ne 28) { throw "Expected 28 question units in R25, got $r25Count" }
            if ([string]$r25.Range('E7').Text -cne '部分') { throw 'R25 status conflict is not surfaced as partial' }
            foreach ($address in 'B7', 'C7', 'D7') {
                if ($null -ne $r25.Range($address).Value2 -and [string]$r25.Range($address).Value2 -ne '') {
                    throw "R25 question score inferred before judgment: $address"
                }
            }
            # These 17 saved cells are human metric judgments/status from the source workbook.
            foreach ($address in @('C56','C57','C58','C59','C60','F69','F70','F71','F72','F73',
                                   'C77','C78','C79','C80','C81','C82','C87')) {
                if (-not (SameValue $sourceBook.Worksheets.Item('R25').Range($address).Value2 $r25.Range($address).Value2)) {
                    throw "One of the 17 saved human inputs changed: R25!$address"
                }
                if ($null -ne $r25.Range($address).Value2 -and [string]$r25.Range($address).Value2 -ne '') { $totalSavedInputs++ }
            }
        }
        $totalQuestions += $reviewerQuestions
        $outputBook.Close($false)
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($outputBook)
        $outputBook = $null
        $sourceBook.Close($false)
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($sourceBook)
        $sourceBook = $null
    }
    if ($totalSessions -ne 48 -or $totalMetrics -ne 768 -or $totalQuestions -ne 506 -or $totalSavedInputs -ne 17) {
        throw "Unexpected totals: sessions=$totalSessions metrics=$totalMetrics questions=$totalQuestions savedInputs=$totalSavedInputs"
    }
} finally {
    if ($outputBook) { $outputBook.Close($false); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($outputBook) }
    if ($sourceBook) { $sourceBook.Close($false); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($sourceBook) }
    if ($excel) { $excel.Quit(); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($excel) }
    [GC]::Collect(); [GC]::WaitForPendingFinalizers()
}
foreach ($path in $files.Keys) {
    if ((Get-Sha256 $path) -ne $files[$path]) { throw "Workbook changed during read-only verification: $path" }
}
Write-Output "Read-only Excel verification passed: 48 sessions, 768 formulas recalculated, 506 question units, R25 status conflict preserved with no score, 17 saved human inputs unchanged, and workbook hashes unchanged."


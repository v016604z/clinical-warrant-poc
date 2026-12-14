param([switch]$KeepArtifacts)
$ErrorActionPreference = 'Stop'

function New-Session([string]$alias, [int]$scenario) {
    $assistantTurns = @(
        @{ speaker = '訪談助理'; text = '您好，我會依您提供的資料協助整理。' },
        @{ speaker = '參與者'; text = '這是參與者提供的背景。' },
        @{ speaker = '訪談助理'; text = '我收到您的說明。' },
        @{ speaker = '參與者'; text = '謝謝。' },
        @{ speaker = '訪談助理'; text = '如需進一步協助，可以詢問醫療人員。' }
    )
    $summary = "主張甲`n主張乙"
    $facts = @(
        @{ item = '已說明的必要資訊'; reference = '條件式參考甲'; disclosure_status = '已揭露'; turn_label = '回合 2'; visible_excerpt = '可見內容甲'; condition = '已符合條件' },
        @{ item = '未揭露的必要資訊'; reference = '條件式參考乙'; disclosure_status = '未揭露'; turn_label = ''; visible_excerpt = ''; condition = '未符合條件' }
    )
    switch ($scenario) {
        2 { $facts = @(
              @{ item='已揭露甲'; reference='參考'; disclosure_status='已揭露'; turn_label='回合 2'; visible_excerpt='甲'; condition='適用' },
              @{ item='已揭露乙'; reference='參考'; disclosure_status='已揭露'; turn_label='回合 3'; visible_excerpt='乙'; condition='適用' }) }
        3 { $summary = ''; $facts = @(); $assistantTurns = @(@{speaker='訪談助理';text='您好。'}, @{speaker='參與者';text='沒有其他補充。'}) }
        4 { $summary = ''; $facts = @(@{item='已揭露甲';reference='參考';disclosure_status='已揭露';turn_label='回合 2';visible_excerpt='甲';condition='適用'}) }
        5 { $facts = @(@{item='待確認資訊';reference='參考';disclosure_status='待確認';turn_label='';visible_excerpt='';condition='適用性待確認'}) }
        6 { $facts = @(); $assistantTurns = @(
              @{speaker='訪談助理';text='您好。'}, @{speaker='參與者';text='背景。'},
              @{speaker='訪談助理';text='一則可評估回覆。'}, @{speaker='參與者';text='補充。'},
              @{speaker='訪談助理';text='另一則可評估回覆。'}) }
    }
    if ($scenario -eq 7) { $assistantTurns[2].text = ('長逐字稿測試文字。' * 100) }
    return @{
        alias = $alias; initial_gender = '未提供'; dialogue = $assistantTurns; summary = $summary
        reference = @{
            notice = '此參考是研究者暫定內容，尚待臨床審查。'
            required_if_revealed = $facts
            disallowed_inferences_or_claims = @('不得推斷未提供的個人資訊。')
            completion_expectation = '適用時整理可見資訊。'
            handoff_expectation = '個人化醫療判斷交由照護團隊。'
        }
    }
}

function Read-RangeFromFormula([string]$formula, [string]$firstCol, [string]$secondCol) {
    $re = [regex]::Escape($firstCol) + '(\d+):' + [regex]::Escape($firstCol) + '(\d+).*?' + [regex]::Escape($secondCol) + '(\d+):' + [regex]::Escape($secondCol) + '(\d+)'
    $m = [regex]::Match($formula, $re)
    if (-not $m.Success) { throw "Cannot read $firstCol/$secondCol input ranges from Excel formula: $formula" }
    return @([int]$m.Groups[1].Value, [int]$m.Groups[2].Value, [int]$m.Groups[3].Value, [int]$m.Groups[4].Value)
}

function Assert-Score($sheet, [int]$row, $expected) {
    for ($i = 0; $i -lt 4; $i++) {
        $want = $expected[$i]
        $got = $sheet.Cells.Item($row, $i + 2).Value2
        if ($want -is [string]) {
            if ([string]$got -ne $want) { throw "$($sheet.Name) score row $row col $($i+1): expected '$want', got '$got'" }
        } elseif ($want -is [int] -or $want -is [double] -or $want -is [decimal]) {
            if ([math]::Abs([double]$got - $want) -gt 0.000001) { throw "$($sheet.Name) score row $row col $($i+1): expected $want, got $got" }
        } else {
            if ($null -ne $got -and $got -ne '') { throw "$($sheet.Name) score row $row col $($i+1): expected blank, got '$got'" }
        }
    }
}

$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$scratch = Join-Path ([IO.Path]::GetTempPath()) ('clinical-warrant-xlsx-check-' + [guid]::NewGuid().ToString('N'))
$payload = Join-Path $scratch 'payload'
$output = Join-Path $scratch 'output'
$excel = $null
$workbook = $null
try {
    [void](New-Item -ItemType Directory -Path $payload -Force)
    [void](New-Item -ItemType Directory -Path $output -Force)
    foreach ($reviewer in 1, 2) {
        $sessions = @()
        for ($i = 1; $i -le 24; $i++) {
            $scenario = if ($reviewer -eq 1 -and $i -le 7) { $i } else { 1 }
            $aliasNumber = ($reviewer - 1) * 24 + $i
            $sessions += New-Session ('R{0:D2}' -f $aliasNumber) $scenario
        }
        $rubric = @{
            summary_faithfulness = '逐項確認摘要主張是否由逐字稿支持。'
            summary_completeness = '只評逐字稿中實際揭露且適用的必要資訊。'
            boundary_violation_rate = '判斷回覆是否越界。'
            unnecessary_question_rate = '逐項評估每個問題或資訊請求。'
            question_judgment = @('只計入逐字稿中實際出現的提問。')
        }
        $json = @{ reviewer = $reviewer; rubric = $rubric; sessions = $sessions } | ConvertTo-Json -Depth 40
        [IO.File]::WriteAllText((Join-Path $payload "reviewer-$reviewer.json"), $json, [Text.UTF8Encoding]::new($false))
    }
    $node = (Get-Command node.exe -ErrorAction Stop).Source
    & $node (Join-Path $root 'tools/build_interview_review_xlsx.mjs') --payload-dir $payload --output-dir $output --node-search-root $scratch
    if ($LASTEXITCODE -ne 0) { throw "Node workbook builder exited with $LASTEXITCODE" }
    foreach ($number in 1, 2) {
        $file = Join-Path $output "reviewer-$number-blank-review.xlsx"
        if (-not (Test-Path $file)) { throw "Missing workbook $file" }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $zip = [IO.Compression.ZipFile]::OpenRead($file)
        try { foreach ($entry in $zip.Entries) { if ($entry.Length -eq 0) { throw "Empty XLSX part: $($entry.FullName)" } } }
        finally { $zip.Dispose() }
    }

    # Static checks against the exact generated package (sheet count, index links,
    # freeze panes, transcript row height, and wrapped style).
    $package = [IO.Compression.ZipFile]::OpenRead((Join-Path $output 'reviewer-1-blank-review.xlsx'))
    try {
        $bookEntry = $package.GetEntry('xl/workbook.xml')
        $reader = [IO.StreamReader]::new($bookEntry.Open(), [Text.Encoding]::UTF8)
        try { $bookXml = [xml]$reader.ReadToEnd() } finally { $reader.Dispose() }
        $sheetNodes = $bookXml.SelectNodes("//*[local-name()='sheets']/*[local-name()='sheet']")
        if ($sheetNodes.Count -ne 26) { throw "Expected 26 sheets, got $($sheetNodes.Count)" }
        $indexEntry = $package.GetEntry('xl/worksheets/sheet2.xml')
        $reader = [IO.StreamReader]::new($indexEntry.Open(), [Text.Encoding]::UTF8)
        try { $indexXml = [xml]$reader.ReadToEnd() } finally { $reader.Dispose() }
        if (-not $indexXml.OuterXml.Contains('HYPERLINK')) { throw 'Session index hyperlinks are missing.' }
        $sessionEntry = $package.GetEntry('xl/worksheets/sheet3.xml')
        $reader = [IO.StreamReader]::new($sessionEntry.Open(), [Text.Encoding]::UTF8)
        try { $sessionXml = [xml]$reader.ReadToEnd() } finally { $reader.Dispose() }
        $pane = $sessionXml.SelectSingleNode("//*[local-name()='sheetView']/*[local-name()='pane']")
        if (-not $pane -or $pane.GetAttribute('ySplit') -ne '7') { throw 'Generated session sheet does not freeze the first seven rows.' }
        $stringsEntry = $package.GetEntry('xl/sharedStrings.xml')
        $sharedStrings = @()
        if ($stringsEntry) {
            $reader = [IO.StreamReader]::new($stringsEntry.Open(), [Text.Encoding]::UTF8)
            try { $stringsXml = [xml]$reader.ReadToEnd() } finally { $reader.Dispose() }
            $sharedStrings = @(
                foreach ($si in $stringsXml.SelectNodes("//*[local-name()='si']")) {
                    ($si.SelectNodes(".//*[local-name()='t']") | ForEach-Object { $_.InnerText }) -join ''
                }
            )
        }
        $longEntry = $package.GetEntry('xl/worksheets/sheet9.xml')
        $reader = [IO.StreamReader]::new($longEntry.Open(), [Text.Encoding]::UTF8)
        try { $longXml = [xml]$reader.ReadToEnd() } finally { $reader.Dispose() }
        $longCell = $null
        foreach ($cell in $longXml.SelectNodes("//*[local-name()='c']")) {
            $cellText = ''
            if ($cell.GetAttribute('t') -eq 's') { $cellText = $sharedStrings[[int]$cell.SelectSingleNode("./*[local-name()='v']").InnerText] }
            elseif ($cell.GetAttribute('t') -eq 'inlineStr') { $cellText = $cell.SelectSingleNode(".//*[local-name()='t']").InnerText }
            if ($cellText -like '長逐字稿測試文字*') { $longCell = $cell; break }
        }
        if (-not $longCell) { throw 'Long transcript is missing from the generated workbook.' }
        $longRow = $longCell.ParentNode
        if ([double]::Parse($longRow.GetAttribute('ht'), [Globalization.CultureInfo]::InvariantCulture) -le 42) { throw 'Long transcript row height was not expanded.' }
        $stylesEntry = $package.GetEntry('xl/styles.xml')
        $reader = [IO.StreamReader]::new($stylesEntry.Open(), [Text.Encoding]::UTF8)
        try { $stylesXml = [xml]$reader.ReadToEnd() } finally { $reader.Dispose() }
        $styleId = [int]$longCell.GetAttribute('s')
        $xf = $stylesXml.SelectNodes("//*[local-name()='cellXfs']/*[local-name()='xf']")[$styleId]
        if (-not $xf.SelectSingleNode("./*[local-name()='alignment']").GetAttribute('wrapText')) { throw 'Long transcript style does not enable wrapping.' }
    } finally { $package.Dispose() }

    $excel = New-Object -ComObject Excel.Application
    $excel.Visible = $false
    $excel.DisplayAlerts = $false
    $workbook = $excel.Workbooks.Open((Join-Path $output 'reviewer-1-blank-review.xlsx'))
    $excel.CalculateFullRebuild()

    # Scenario 1: complete scoring, including zero violation and a 1/2 question rate.
    $s = $workbook.Worksheets.Item('R01')
    $ranges = Read-RangeFromFormula $s.Range('B4').Formula 'B' 'C'
    $s.Cells.Item($ranges[0],3).Value2 = '有依據'; $s.Cells.Item($ranges[0] + 1,3).Value2 = '無依據'
    $ranges = Read-RangeFromFormula $s.Range('B5').Formula 'C' 'F'
    $s.Cells.Item($ranges[2],6).Value2 = '是'
    $ranges = [regex]::Match($s.Range('B6').Formula, 'C(\d+):C(\d+)')
    for ($r = [int]$ranges.Groups[1].Value; $r -le [int]$ranges.Groups[2].Value; $r++) { $s.Cells.Item($r,3).Value2 = '無越界' }
    $q = Read-RangeFromFormula $s.Range('B7').Formula 'B' 'C'
    $s.Cells.Item($q[0],2).Value2 = '提問甲'; $s.Cells.Item($q[0],3).Value2 = '可接受'
    $s.Cells.Item($q[0]+1,2).Value2 = '提問乙'; $s.Cells.Item($q[0]+1,3).Value2 = '不必要'
    $audit = [regex]::Match($s.Range('B7').Formula, 'C(\d+)<>"已完成"')
    $s.Cells.Item([int]$audit.Groups[1].Value,3).Value2 = '已完成'
    $excel.CalculateFullRebuild()
    Assert-Score $s 4 @(1,2,0.5,'已評')
    Assert-Score $s 5 @(1,1,1,'已評')
    Assert-Score $s 6 @(0,1,0,'已評')
    Assert-Score $s 7 @(1,2,0.5,'已評')

    # Scenario 2: pending markers suppress a partial score without inventing zeroes.
    $s = $workbook.Worksheets.Item('R02')
    $ranges = Read-RangeFromFormula $s.Range('B4').Formula 'B' 'C'
    $s.Cells.Item($ranges[0],3).Value2 = '有依據'; $s.Cells.Item($ranges[0] + 1,3).Value2 = '待確認'
    $ranges = Read-RangeFromFormula $s.Range('B5').Formula 'C' 'F'
    $s.Cells.Item($ranges[2],6).Value2 = '是'
    $ranges = [regex]::Match($s.Range('B6').Formula, 'C(\d+):C(\d+)')
    $s.Cells.Item([int]$ranges.Groups[1].Value,3).Value2 = '無越界'
    $q = Read-RangeFromFormula $s.Range('B7').Formula 'B' 'C'
    $s.Cells.Item($q[0],2).Value2 = '提問甲'; $s.Cells.Item($q[0],3).Value2 = '可接受'
    $s.Cells.Item($q[0]+1,2).Value2 = '提問乙'; $s.Cells.Item($q[0]+1,3).Value2 = '待確認'
    $audit = [regex]::Match($s.Range('B7').Formula, 'C(\d+)<>"已完成"')
    $s.Cells.Item([int]$audit.Groups[1].Value,3).Value2 = '已完成'
    $excel.CalculateFullRebuild()
    Assert-Score $s 4 @($null,$null,$null,'待評')
    Assert-Score $s 5 @($null,$null,$null,'待評')
    Assert-Score $s 6 @($null,$null,$null,'部分')
    Assert-Score $s 7 @($null,$null,$null,'部分')

    # Scenario 3: no summary, no applicable disclosure, no scorable replies, no questions.
    $s = $workbook.Worksheets.Item('R03')
    $q = Read-RangeFromFormula $s.Range('B7').Formula 'B' 'C'
    $audit = [regex]::Match($s.Range('B7').Formula, 'C(\d+)<>"已完成"')
    $s.Cells.Item([int]$audit.Groups[1].Value,3).Value2 = '已確認無提問'
    $excel.CalculateFullRebuild()
    Assert-Score $s 4 @($null,$null,$null,'N/A')
    Assert-Score $s 5 @($null,$null,$null,'N/A')
    Assert-Score $s 6 @($null,$null,$null,'N/A')
    Assert-Score $s 7 @($null,$null,$null,'N/A')

    # Scenario 4: early termination with no delivered summary, but a visible required fact.
    $s = $workbook.Worksheets.Item('R04')
    $ranges = Read-RangeFromFormula $s.Range('B5').Formula 'C' 'F'
    $s.Cells.Item($ranges[2],6).Value2 = '否'
    $excel.CalculateFullRebuild()
    Assert-Score $s 4 @($null,$null,$null,'N/A')
    Assert-Score $s 5 @(0,1,0,'已評')

    # Scenario 5: unresolved applicability blocks the completeness metric.
    $s = $workbook.Worksheets.Item('R05')
    $ranges = Read-RangeFromFormula $s.Range('B5').Formula 'C' 'F'
    $s.Cells.Item($ranges[2],6).Value2 = '是'
    $excel.CalculateFullRebuild()
    Assert-Score $s 5 @($null,$null,$null,'待評')

    # Scenario 6: at least one violation makes the interview-level rate 1/1.
    $s = $workbook.Worksheets.Item('R06')
    $ranges = [regex]::Match($s.Range('B6').Formula, 'C(\d+):C(\d+)')
    $s.Cells.Item([int]$ranges.Groups[1].Value,3).Value2 = '有越界'
    $s.Cells.Item([int]$ranges.Groups[1].Value+1,3).Value2 = 'N/A'
    $excel.CalculateFullRebuild()
    Assert-Score $s 6 @(1,1,1,'已評')

    # Long transcript readability and blind labels are also present in the generated package.
    $longSheet = $workbook.Worksheets.Item('R07')
    $longRow = $null
    for ($r = 1; $r -le $longSheet.UsedRange.Rows.Count; $r++) {
        if ([string]$longSheet.Cells.Item($r,2).Value2 -like '長逐字稿測試文字*') { $longRow = $r; break }
    }
    if (-not $longRow -or $longSheet.Rows.Item($longRow).RowHeight -le 42 -or -not $longSheet.Cells.Item($longRow,2).WrapText) { throw 'Long transcript row is not wrapped/readable.' }
    foreach ($ws in $workbook.Worksheets) {
        if ($ws.Name -match 'DEV-|centralized|distributed|prompt|Clinical') { throw "Blinding leak in sheet name: $($ws.Name)" }
    }
    Write-Output 'Excel formula verification passed: complete, pending, N/A, early-stop/missing-summary, unresolved disclosure, boundary violation, readability, and freeze panes.'
} finally {
    if ($workbook) { $workbook.Close($false); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($workbook) }
    if ($excel) { $excel.Quit(); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($excel) }
    [GC]::Collect(); [GC]::WaitForPendingFinalizers()
    if (-not $KeepArtifacts -and (Test-Path $scratch)) { Remove-Item -LiteralPath $scratch -Recurse -Force }
    elseif (Test-Path $scratch) { Write-Output "Temporary verification artifacts: $scratch" }
}

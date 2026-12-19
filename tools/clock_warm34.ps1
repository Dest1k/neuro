# Inline before listener creation, in the process that defines New-Request.
# A child scope keeps temporary values apart from live request state.
$profileWarm34 = & {
    [byte[]]$frame34 = 78,84,67,54,1,35,1,2,3,4,5,6,7,8
    $watch34 = [Diagnostics.Stopwatch]::StartNew()
    $packet34 = New-Request $frame34
    $build34 = $watch34.Elapsed.Ticks
    if ($packet34.Length -ne 48 -or $packet34[0] -ne 35 -or
        $packet34[2] -ne 6 -or $packet34[3] -ne 32) {throw 'warm profile'}
    for ($j34 = 1; $j34 -lt 40; $j34++) {
        if ($j34 -ne 2 -and $j34 -ne 3 -and $packet34[$j34] -ne 0) {throw 'warm padding'}
    }
    for ($j34 = 0; $j34 -lt 8; $j34++) {
        if ($packet34[40+$j34] -ne $frame34[6+$j34]) {throw 'warm field'}
    }
    [ordered]@{build_ticks=$build34;checked_ticks=$watch34.Elapsed.Ticks}
}

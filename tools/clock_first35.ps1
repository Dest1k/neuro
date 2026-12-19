# Inline before READY. The caller must stop on failure. Never reuse this
# result as authorization for a frame. Keep the existing request lookup.
$firstDns35 = & {
    $clock35 = [Diagnostics.Stopwatch]::StartNew()
    $step35 = 'resolve'
    try {
        $query35 = [Net.Dns]::GetHostAddressesAsync('ntp.ubuntu.com')
        $step35 = 'wait'
        if (-not $query35.Wait((Time-Left $clock35))) {throw 'timeout'}
        $step35 = 'address'
        if ($query35.Result -notcontains $addr) {throw 'address'}
        $step35 = 'deadline'
        if ($clock35.ElapsedMilliseconds -ge 1200L) {throw 'timeout'}
        [ordered]@{ok=$true;ticks=$clock35.Elapsed.Ticks}
    } catch {
        [ordered]@{ok=$false;ticks=$clock35.Elapsed.Ticks;stage=$step35;error=$_.Exception.GetBaseException().GetType().Name}
    }
}

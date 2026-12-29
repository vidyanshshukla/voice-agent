$base = "https://dispatch-juggling-prewashed.ngrok-free.dev"
$qs   = "visit_id=1&customer_id=1&attempt_no=1"

$cases = @(
  @{ Name = "inbound_initial";   Path = "/voice/inbound"; Fields = @("CallSid=CA_INBOUND_1") },
  @{ Name = "dtmf_1_confirm";    Path = "/voice/outcome"; Fields = @("CallSid=CA_DTMF_1", "Digits=1") },
  @{ Name = "dtmf_2_cancel";     Path = "/voice/outcome"; Fields = @("CallSid=CA_DTMF_2", "Digits=2") },
  @{ Name = "dtmf_3_reschedule"; Path = "/voice/outcome"; Fields = @("CallSid=CA_DTMF_3", "Digits=3") },
  @{ Name = "speech_dnc";        Path = "/voice/outcome"; Fields = @("CallSid=CA_DNC_1", "SpeechResult=do not call me again") },
  @{ Name = "speech_not_home";   Path = "/voice/outcome"; Fields = @("CallSid=CA_SPEECH_1", "SpeechResult=actually I will not be home") },
  @{ Name = "empty_redirect";    Path = "/voice/outcome"; Fields = @("CallSid=CA_EMPTY_1") }
)

foreach ($c in $cases) {
  $url = "$base$($c.Path)?$qs"
  $args = @("-sS", "-w", "`nHTTP:%{http_code} TIME:%{time_total}s`n", "--http1.1", "-X", "POST", $url)
  foreach ($f in $c.Fields) { $args += @("-F", $f) }

  Write-Host "=== $($c.Name) ===" -ForegroundColor Cyan
  $out = & curl.exe @args
  Write-Host $out
}

param(
    [string]$BaseUrl = "http://127.0.0.1:8000",
    [string]$BusinessToken = "",
    [string]$SessionTitle = "PowerShell Kelly Agent Test",
    [string]$Message = "Give me a quick Kelly runtime check.",
    [switch]$SkipRuntime,
    [switch]$SkipAgent,
    [switch]$KeepSession
)

$ErrorActionPreference = "Stop"

function Write-Step {
    param([string]$Text)
    Write-Host "`n==> $Text" -ForegroundColor Cyan
}

function Write-Json {
    param($Data)
    $Data | ConvertTo-Json -Depth 10
}

function Invoke-KellyJsonRequest {
    param(
        [Parameter(Mandatory = $true)][string]$Method,
        [Parameter(Mandatory = $true)][string]$Uri,
        [object]$Body = $null,
        [hashtable]$Headers = @{}
    )

    $requestParams = @{
        Method      = $Method
        Uri         = $Uri
        Headers     = $Headers
        ContentType = "application/json"
    }

    if ($null -ne $Body) {
        $requestParams.Body = ($Body | ConvertTo-Json -Depth 10)
    }

    return Invoke-RestMethod @requestParams
}

$trimmedBaseUrl = $BaseUrl.TrimEnd("/")
$kellyBase = "$trimmedBaseUrl/api/v1/kelly"
$runtimeBase = "$kellyBase/runtime"
$agentBase = "$kellyBase/agent"

Write-Host "Kelly base URL: $kellyBase" -ForegroundColor Yellow

if (-not $SkipRuntime) {
    Write-Step "GET runtime overview"
    $overview = Invoke-KellyJsonRequest -Method GET -Uri $runtimeBase
    Write-Host (Write-Json $overview)

    $eventPayload = @{
        event_type = "powershell.test"
        source     = "test_kelly_agent_runtime.ps1"
        status     = "ok"
        payload    = @{
            mode      = "runtime"
            timestamp = (Get-Date).ToString("o")
        }
    }

    Write-Step "POST runtime event"
    $eventResponse = Invoke-KellyJsonRequest -Method POST -Uri "$runtimeBase/events" -Body $eventPayload
    Write-Host (Write-Json $eventResponse)

    $heartbeatPayload = @{
        source  = "test_kelly_agent_runtime.ps1"
        status  = "alive"
        payload = @{
            mode      = "runtime"
            timestamp = (Get-Date).ToString("o")
        }
    }

    Write-Step "POST runtime heartbeat"
    $heartbeatResponse = Invoke-KellyJsonRequest -Method POST -Uri "$runtimeBase/heartbeat" -Body $heartbeatPayload
    Write-Host (Write-Json $heartbeatResponse)
}

if ($SkipAgent) {
    Write-Host "Skipping agent flow by request." -ForegroundColor DarkYellow
    exit 0
}

Write-Step "GET recommended agent prompts"
$prompts = Invoke-KellyJsonRequest -Method GET -Uri "$agentBase/prompts"
Write-Host (Write-Json $prompts)

if ([string]::IsNullOrWhiteSpace($BusinessToken)) {
    Write-Host "No business token supplied. Skipping authenticated session/message flow." -ForegroundColor DarkYellow
    exit 0
}

$authHeaders = @{ Authorization = "Bearer $BusinessToken" }
$sessionId = $null

try {
    Write-Step "GET agent sessions"
    $sessions = Invoke-KellyJsonRequest -Method GET -Uri "$agentBase/sessions" -Headers $authHeaders
    Write-Host (Write-Json $sessions)

    Write-Step "POST create agent session"
    $createdSession = Invoke-KellyJsonRequest -Method POST -Uri "$agentBase/sessions" -Headers $authHeaders -Body @{ title = $SessionTitle }
    $sessionId = $createdSession.session_id
    Write-Host (Write-Json $createdSession)

    Write-Step "GET agent session detail"
    $sessionDetail = Invoke-KellyJsonRequest -Method GET -Uri "$agentBase/sessions/$sessionId" -Headers $authHeaders
    Write-Host (Write-Json $sessionDetail)

    Write-Step "POST agent message"
    $messageResponse = Invoke-KellyJsonRequest -Method POST -Uri "$agentBase/sessions/$sessionId/messages" -Headers $authHeaders -Body @{ content = $Message }
    Write-Host (Write-Json $messageResponse)

    Write-Step "GET agent session detail after message"
    $updatedSessionDetail = Invoke-KellyJsonRequest -Method GET -Uri "$agentBase/sessions/$sessionId" -Headers $authHeaders
    Write-Host (Write-Json $updatedSessionDetail)
}
finally {
    if ($sessionId -and -not $KeepSession) {
        Write-Step "DELETE agent session"
        Invoke-RestMethod -Method DELETE -Uri "$agentBase/sessions/$sessionId" -Headers $authHeaders | Out-Null
        Write-Host "Deleted session $sessionId" -ForegroundColor Green
    }
    elseif ($sessionId) {
        Write-Host "Keeping session $sessionId" -ForegroundColor DarkYellow
    }
}
